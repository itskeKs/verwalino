import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { DataTable } from "../components/ui/table";
import { useConfirm } from "../components/ui/useConfirm";
import { clearFileInput } from "../components/ui/form-control";
import { FileField } from "../components/ui/file-field";
import { Select } from "../components/ui/select";
/**
 * Mandate detail -- Stammdaten des Mandats + Dokumente (Verträge/Unterlagen).
 *
 * Dokumente: Upload (Schreibrolle), Liste mit Download und Löschen. Belegt z. B.
 * Verwaltervertrag, Bankkonto-Unterlagen, Vollmachten, Versicherungen.
 */

import { useEffect, useState, useCallback, useRef } from "react";
import { formatDate, formatDateTime, formatFileSize } from "../lib/format";
import { useParams, Link } from "react-router-dom";
import { Upload, Download, Trash2, FileText } from "lucide-react";
import {
  getMandate,
  updateMandate,
  listMandateDocuments,
  uploadMandateDocument,
  mandateDocumentDownloadUrl,
  deleteMandateDocument,
  archiveMandateDocument,
} from "../api/endpoints";
import type { Mandate, MandateDocument, MandateDocType } from "../api/types";
import { MasterDataEditor } from "../components/MasterDataEditor";
import { SearchChoice } from "../components/SearchChoice";
import { errorMessage } from "../api/client";
import { ListBackLink } from "../components/ListBackLink";
import { useFormOpener } from "../components/openForm";
import { managementLabel } from "../lib/domainLabels";
import { useAuth } from "../auth/useAuth";
import { Card, CardHeader, CardTitle, CardContent } from "../components/ui/card";
import { Button } from "../components/ui/button";
import { Badge, type BadgeTone } from "../components/ui/badge";
import { BreakableText } from "../components/ui/BreakableText";

const MANDATE_TYPE_LABELS: Record<Mandate["mandate_type"], string> = {
  WEG: "WEG-Verwaltung",
  MIET: "Mietverwaltung",
  SEV: "Sondereigentum (SEV)",
};

const DOC_TYPE_OPTIONS: { value: MandateDocType; label: string }[] = [
  { value: "VERWALTERVERTRAG", label: "Verwaltervertrag" },
  { value: "BANKKONTO", label: "Bankkonto-Unterlagen" },
  { value: "VOLLMACHT", label: "Vollmacht" },
  { value: "VERSICHERUNG", label: "Versicherung" },
  { value: "SONSTIGES", label: "Sonstiges" },
];

const DOC_TYPE_LABELS: Record<MandateDocType, string> = {
  VERWALTERVERTRAG: "Verwaltervertrag",
  BANKKONTO: "Bankkonto-Unterlagen",
  VOLLMACHT: "Vollmacht",
  VERSICHERUNG: "Versicherung",
  SONSTIGES: "Sonstiges",
};

const DOC_TYPE_TONES: Record<MandateDocType, BadgeTone> = {
  VERWALTERVERTRAG: "primary",
  BANKKONTO: "success",
  VOLLMACHT: "warning",
  VERSICHERUNG: "info",
  SONSTIGES: "default",
};

interface DocumentScope { id: string; label: string; scope_type: string; valid_from: string; valid_to: string | null }

export function MandateDetailPage() {
  const { mandateId } = useParams<{ mandateId: string }>();
  return mandateId ? <MandateDetail key={mandateId} mandateId={mandateId} /> : <p>Mandat nicht gefunden.</p>;
}

function MandateDetail({ mandateId }: { mandateId: string }) {
  const { session } = useAuth();
  const isWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";

  const [mandate, setMandate] = useState<Mandate | null>(null);
  const [docs, setDocs] = useState<MandateDocument[]>([]);
  const [scope, setScope] = useState<DocumentScope | null>(null);
  const [scopeReason, setScopeReason] = useState("");
  const [includeArchived, setIncludeArchived] = useState(false);
  const [archiveDoc, setArchiveDoc] = useState<string | null>(null);
  const [archiveReason, setArchiveReason] = useState("");
  const [archiving, setArchiving] = useState(false);
  const { formRef: archiveFormRef, press: pressArchive } = useFormOpener<HTMLFormElement>(archiveDoc !== null);
  const requestVersion = useRef<symbol | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [docType, setDocType] = useState<MandateDocType>("VERWALTERVERTRAG");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const reload = useCallback(() => {
    if (!mandateId) return;
    const version = Symbol();
    requestVersion.current = version;
    setLoading(true);
    setError(null);
    setDocs([]);
    Promise.all([getMandate(mandateId), listMandateDocuments(mandateId, includeArchived)])
      .then(([m, d]) => {
        if (version !== requestVersion.current) return;
        setMandate(m);
        setDocs(d);
      })
      .catch((err) => { if (version === requestVersion.current) setError(errorMessage(err)); })
      .finally(() => { if (version === requestVersion.current) setLoading(false); });
  }, [mandateId, includeArchived]);

  useEffect(() => {
    reload();
    return () => { requestVersion.current = null; };
  }, [reload]);

  async function handleUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!mandateId || !file || (!scope || !scopeReason.trim())) return;
    setUploading(true);
    setUploadError(null);
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("doc_type", docType);
      fd.append("title", title);
      if (scope) { fd.append("accounting_scope_id", scope.id); fd.append("scope_reason", scopeReason.trim()); }
      await uploadMandateDocument(mandateId, fd);
      setTitle("");
      setFile(null);
      setDocType("VERWALTERVERTRAG");
      // reset the native file input
      const input = document.getElementById("mandate-file") as HTMLInputElement | null;
      clearFileInput(input);
      reload();
    } catch (err) {
      setUploadError(errorMessage(err));
    } finally {
      setUploading(false);
    }
  }

  const confirm = useConfirm();
  async function handleDelete(docId: string) {
    if (!mandateId) return;
    const version = requestVersion.current;
    if (!await confirm({ title: "Dokument wirklich löschen?", description: "Das Dokument wird gelöscht.", action: "Löschen", destructive: true })
        || version !== requestVersion.current) return;
    try {
      await deleteMandateDocument(mandateId, docId);
      reload();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function handleArchive(e: React.FormEvent) {
    e.preventDefault();
    if (!archiveDoc || !archiveReason.trim() || archiving) return;
    setArchiving(true); setError(null);
    try {
      await archiveMandateDocument(mandateId, archiveDoc, archiveReason.trim());
      setArchiveDoc(null); setArchiveReason(""); reload();
    } catch (err) { setError(errorMessage(err)); } finally { setArchiving(false); }
  }

  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!mandate) return (
    <div className="grid gap-6">
      <p><ListBackLink to="/mandate" className="link">&larr; Alle Mandate</ListBackLink></p>
      <h1>Mandat</h1>
      <ListState flush loading={false} error={error ?? "Mandat nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  return (
    <div className="grid gap-6">
      <p><ListBackLink to="/mandate" className="link">&larr; Alle Mandate</ListBackLink></p>

      <div className="flex flex-wrap items-center gap-4 [&>*]:!my-0">
        <h1><BreakableText>{mandate.label || "Mandat"}</BreakableText></h1>
        <Badge tone={mandate.mandate_type === "WEG" ? "primary" : mandate.mandate_type === "MIET" ? "success" : "warning"}>
          {MANDATE_TYPE_LABELS[mandate.mandate_type]}
        </Badge>
      </div>

      {error && <Notice tone="error">Unterlagen derzeit nicht verfügbar. Bitte neu laden. {error}</Notice>}

      <Card className="grid gap-4">
        <CardHeader className="pb-0">
          <CardTitle>Stammdaten</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 [&>*]:!my-0">
          {session?.role === "OWNER_ADMIN" && <div className="actions"><MasterDataEditor title="Mandat bearbeiten"
            initial={{ label: mandate.label, mandate_type: mandate.mandate_type, start_date: mandate.start_date, end_date: mandate.end_date }}
            fields={[{ key: "label", label: "Bezeichnung", maxLength: 255 }, { key: "mandate_type", label: "Verwaltungsart", options: Object.entries(MANDATE_TYPE_LABELS).map(([value, label]) => ({ value, label })) }, { key: "start_date", label: "Beginn", date: true }, { key: "end_date", label: "Ende", date: true, nullable: true }]}
            save={changes => updateMandate(mandate.id, changes)} onSaved={reload}
            confirmChanges={changes => changes.end_date ? { title: "Mandat zum angegebenen Datum beenden?", description: "Historische Daten bleiben erhalten." } : null}
            description="Mandatsstammdaten ändern. Gebundene Abrechnungskreise werden nicht verändert. Bereits gebundene Zeiträume oder Verwaltungsarten können gesperrt sein." /></div>}
          <DataTable>
            <tbody>
              <tr><th scope="row">Art</th><td>{MANDATE_TYPE_LABELS[mandate.mandate_type]}</td></tr>
              <tr><th scope="row">Bezeichnung</th><td><BreakableText>{mandate.label || "—"}</BreakableText></td></tr>
              <tr><th scope="row">Beginn</th><td>{formatDate(mandate.start_date)}</td></tr>
              <tr><th scope="row">Ende</th><td>{mandate.end_date ? formatDate(mandate.end_date) : "laufend"}</td></tr>
            </tbody>
          </DataTable>
        </CardContent>
      </Card>

      <Card className="grid gap-4">
        <CardHeader className="pb-0">
          <CardTitle>Zugängliche Dokumente</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 [&>*]:!my-0">
          <p>Diese Liste enthält nur Unterlagen mit Ihren aktuellen Leserechten und ist keine vollständige Mandatsakte. Alte Unterlagen ohne geprüfte Bereichszuordnung bleiben in Quarantäne und sind hier nicht zugänglich.</p>
          <label className="choice-hang"><input type="checkbox" checked={includeArchived} onChange={e => setIncludeArchived(e.target.checked)} /> <span>Archivierte Unterlagen anzeigen</span></label>
          <div className="actions"><Button type="button" onClick={reload}>Unterlagen neu laden</Button></div>
          {isWrite && (
            <form onSubmit={handleUpload} className="rounded-md border border-border bg-secondary/40 p-4">
              <p className="text-sm font-medium">Dokument hochladen</p>
              <p className="text-sm">Laden Sie ein eigenständig vorliegendes Original in einen ausdrücklich berechtigten Bereich hoch. Alte Unterlagen ohne geprüfte Zuordnung bleiben in Quarantäne; historische Upload-Angaben belegen keine Herkunft.</p>
              {uploadError && <Notice tone="error">{uploadError}</Notice>}
              <fieldset className="select-caption-grid form-grid [&>*]:!my-0" disabled={uploading} style={{ border: 0, padding: 0, minWidth: 0 }}>
                <SearchChoice<DocumentScope> endpoint={`/api/accounting-scopes/page?management_mandate_id=${mandateId}&capability=prepare`}
                  value={scope} onChange={setScope} required label="Bereich für neuen Upload *"
                  none={<>Für dieses Mandat steht kein Bereich zur Auswahl, in den Sie hochladen dürfen. Ein Administrator legt ihn unter <Link to="/berechtigungen/teamrechte" className="link underline">Teamrechte</Link> mit „Bereich anlegen“ an (dort das Mandat wählen) und erteilt Ihnen das Recht „Vorbereiten“.</>}
                  display={item => `${item.label} · ${managementLabel(item.scope_type)} · ${formatDate(item.valid_from)} – ${item.valid_to ? formatDate(item.valid_to) : "offen"}`} />
                {scope && <label>Begründung der Bereichszuordnung<input required maxLength={2000} value={scopeReason} onChange={e => setScopeReason(e.target.value)} /></label>}
                {scope && <p className="form-full-width">Prüfen Sie, dass der gesamte Dateiinhalt für diesen Bereich bestimmt ist. Die Zuordnung und das Original werden unveränderlich gespeichert.</p>}
                <label>
                  Art *
                  <Select
                    required
                    value={docType}
                    onChange={(e) => setDocType(e.target.value as MandateDocType)}
                  >
                    {DOC_TYPE_OPTIONS.map((o) => (
                      <option key={o.value} value={o.value}>{o.label}</option>
                    ))}
                  </Select>
                </label>
                <label>
                  Bezeichnung
                  <input
                    type="text"
                    placeholder="z. B. Verwaltervertrag 2024"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                  />
                </label>
                <div className="form-full-width">
                  <FileField caption="Datei *"
                    id="mandate-file"
                    required
                    onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                  />
                </div>
                <div className="actions form-full-width">
                  <Button type="submit" disabled={uploading || !file || !scope || !scopeReason.trim()}>
                    <Upload className="h-4 w-4" />
                    {uploading ? "Lade hoch…" : "Hochladen"}
                  </Button>
                </div>
              </fieldset>
            </form>
          )}

          {archiveDoc && <form ref={archiveFormRef} onSubmit={handleArchive}>
            <label>Begründung der Archivierung<input required maxLength={2000} disabled={archiving} value={archiveReason} onChange={e => setArchiveReason(e.target.value)} /></label>
            <div className="actions">
              <Button type="submit" disabled={archiving || !archiveReason.trim()}>Archivierung speichern</Button>
              <Button type="button" disabled={archiving} onClick={() => setArchiveDoc(null)}>Abbrechen</Button>
            </div>
            <p>Original und Zuordnung bleiben erhalten. Archivierte Unterlagen können weiterhin mit Exportrecht geöffnet werden.</p>
          </form>}
          {error ? null : docs.length === 0 ? (
            <ListState flush loading={false} error={null} retry={reload} empty="Keine zugänglichen Unterlagen für diese Auswahl." />
          ) : (
            <DataTable wide>
                <thead>
                  <tr>
                    <th>Art</th>
                    <th>Bezeichnung / Datei</th>
                    <th>Größe</th>
                    <th>Hochgeladen</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((d) => (
                    <tr key={d.id}>
                      <td>
                        <Badge tone={DOC_TYPE_TONES[d.doc_type]}>
                          {DOC_TYPE_LABELS[d.doc_type]}
                        </Badge>
                      </td>
                      <td>
                        <div className="flex items-center gap-2">
                          <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                          <span className="font-medium">
                            <BreakableText>{d.title || d.original_filename || "Dokument"}</BreakableText>
                          </span>
                        </div>
                        {d.title && d.original_filename && (
                          <span className="text-xs text-muted-foreground"><BreakableText>{d.original_filename}</BreakableText></span>
                        )}
                      </td>
                      <td>{formatFileSize(d.content_byte_size)}<br />{d.accounting_scope_id ? "Bereichsgebunden" : "Ohne Bereich"}{d.archived_at && <span><br />Archiviert · <BreakableText>{d.archive_reason ?? ""}</BreakableText></span>}</td>
                      <td>{d.uploaded_at ? formatDateTime(d.uploaded_at) : "—"}</td>
                      <td>
                        <div className="actions justify-end">
                          <a
                            href={mandateDocumentDownloadUrl(mandate.id, d.id)}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="btn btn--small"
                          >
                            <Download className="h-3.5 w-3.5" /> Öffnen
                          </a>
                          {isWrite && d.accounting_scope_id && !d.archived_at && <Button type="button" onClick={event => { if (pressArchive(event.currentTarget, archiveDoc === d.id)) return; setArchiveDoc(d.id); setArchiveReason(""); }}>Archivieren</Button>}
                          {isWrite && !d.accounting_scope_id && (
                            <button
                              className="btn btn--small btn--danger"
                              onClick={() => handleDelete(d.id)}
                              aria-label="Löschen"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
