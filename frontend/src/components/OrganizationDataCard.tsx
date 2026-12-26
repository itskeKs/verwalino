import { clearFileInput } from "./ui/form-control";
import { FileField } from "./ui/file-field";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, uploadFormData } from "../api/client";
import { Button } from "./ui/button";
import { Notice } from "./ui/notice";
import { ImportCapacityNotice } from "./ImportCapacityNotice";
import { OrganizationDeletion } from "./OrganizationDeletion";
import { readExceededLimits, type ExceededLimit } from "../lib/importCapacity";
import { lifecycleChanged, type OrganizationLifecycle } from "../api/organizationLifecycle";

type ExportSource = "card" | "preview";
type ExportOutcome = { source: ExportSource } & (
  { status: "preparing" | "handed-off" } | { status: "failed"; message: string }
);

function ExportFeedback({ outcome, onClose }: { outcome: ExportOutcome | null; onClose?: () => void }) {
  const handedOff = outcome?.status === "handed-off";
  const preparing = outcome?.status === "preparing";
  return <>
    {handedOff ? (onClose
      ? <Notice tone="success" sticky onClose={onClose}>Das Archiv wurde zum Download an Ihren Browser übergeben.</Notice>
      : <Notice tone="success">Das Archiv wurde zum Download an Ihren Browser übergeben.</Notice>)
      : <p role={preparing ? "status" : undefined} aria-live="polite" aria-atomic="true" className="sr-only">{preparing && "Export wird vorbereitet …"}</p>}
    {outcome?.status === "failed" && <Notice tone="error">{outcome.message}</Notice>}
  </>;
}

export function OrganizationDataCard() {
  const [exportOutcome, setExportOutcome] = useState<ExportOutcome | null>(null);
  const busy = exportOutcome?.status === "preparing";
  const [lifecycleError, setLifecycleError] = useState(false);
  const [importError, setImportError] = useState<{ message: string; code?: string; technicalDetails?: string } | null>(null);
  const [organization, setOrganization] = useState<OrganizationLifecycle | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [resultShown, setResultShown] = useState(true);
  const fileInput = useRef<HTMLInputElement>(null);
  // What the last export says about the import: null while it can be imported (nothing is shown).
  const [exceeded, setExceeded] = useState<ExceededLimit[] | null>(null);
  const refresh = useCallback(() => {
    void api.get<OrganizationLifecycle>("/api/organizations/me").then(value => {
      setOrganization(value);
      setLifecycleError(false);
    }).catch(() => setLifecycleError(true));
  }, []);
  useEffect(() => { refresh(); window.addEventListener("organization-lifecycle-changed", refresh); return () => window.removeEventListener("organization-lifecycle-changed", refresh); }, [refresh]);

  async function restore() {
    if (!file || importing || busy || result !== null) return;
    const data = new FormData(); data.append("file", file);
    setImporting(true);
    setImportError(null);
    try {
      const response = await uploadFormData<{ row_counts: Record<string, number> }>("/api/organizations/import", data);
      const count = Object.values(response.row_counts).reduce((sum, value) => sum + value, 0).toLocaleString("de-DE");
      clearFileInput(fileInput.current);
      setFile(null);
      setResultShown(true);
      setResult(`Import abgeschlossen: ${count} Datensätze aus dem Archiv verarbeitet.`);
      lifecycleChanged();
    } catch (reason) {
      setImportError(reason instanceof ApiError ? reason : {
        message: reason instanceof Error ? reason.message : "Der Import ist fehlgeschlagen.",
      });
    } finally {
      setImporting(false);
    }
  }

  const active = useRef<AbortController | null>(null);
  useEffect(() => () => { active.current?.abort(); }, []);

  async function download(source: ExportSource) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setExportOutcome({ source, status: "preparing" });
    setExceeded(null);
    try {
      const { blob, headers } = await api.getDownload("/api/organizations/export", { method: "POST", signal: controller.signal });
      if (controller.signal.aborted) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = "verwalino-organisation.tar.gz";
        document.body.append(anchor);
        anchor.click();
      } finally {
        anchor.remove(); URL.revokeObjectURL(url);
      }
      setExceeded(readExceededLimits(headers));
      setExportOutcome({ source, status: "handed-off" });
    } catch (reason) {
      if (!controller.signal.aborted) {
        setExportOutcome({
          source,
          status: "failed",
          message: reason instanceof Error ? reason.message : "Export konnte nicht geladen werden. Bitte versuchen Sie es erneut.",
        });
      }
    } finally {
      active.current = null;
    }
  }

  const importBlocked = !file || importing || busy || result !== null;
  const blockedReason = importing ? "Der Import läuft." : result !== null ? "Der Import ist abgeschlossen." : busy ? "Der Import ist erst möglich, wenn der Export beendet ist." : "Wählen Sie zuerst ein Exportarchiv aus.";
  const technicalDetails = importError && [
    importError.code ? `Fehlercode: ${importError.code}` : undefined,
    importError.technicalDetails,
  ].filter(Boolean).join("\n\n");

  return <section className="card grid gap-6 [&>*]:!my-0" role="region" aria-labelledby="organization-data-title">
    <div className="grid gap-4 [&>*]:!my-0">
      <div className="grid gap-2 [&>*]:!my-0">
        <h2 id="organization-data-title" tabIndex={-1}>Organisationsdaten</h2>
        <p className="muted">Der Export enthält die für Sie freigegebenen Daten und Originaldokumente. Daten mit eingeschränkten Freigaben können fehlen. Bewahren Sie das Archiv geschützt auf.</p>
      </div>
      {lifecycleError && <Notice tone="error">Organisationsstatus konnte nicht geladen werden.</Notice>}
      <div className="grid gap-2 [&>*]:!my-0">
        <div className="actions">
          <Button type="button" variant="outline" disabled={busy || importing} onClick={() => void download("card")}>
            {busy ? "Export wird vorbereitet …" : "Daten exportieren"}
          </Button>
        </div>
        <ExportFeedback outcome={exportOutcome?.source === "card" ? exportOutcome : null} onClose={() => setExportOutcome(null)} />
      </div>
      <ImportCapacityNotice limits={exceeded} />
    </div>
    {organization?.import_available && organization.deletion?.status !== "cooling_off" && <div className="grid gap-4 border-t pt-6 [&>*]:!my-0">
      <p className="muted">Importieren Sie ein Verwalino-Exportarchiv. Der Import ist nur in eine leere Organisation möglich. Fehlende Abhängigkeiten oder ungültige Prüfsummen verhindern den gesamten Import.</p>
      <FileField caption="Exportarchiv" ref={fileInput} accept=".tar.gz,application/gzip" onChange={event => setFile(event.target.files?.[0] ?? null)} disabled={importing || result !== null} />
      <div className="grid gap-2 [&>*]:!my-0">
        <div className="actions">
          <Button type="button" variant="outline" disabled={importBlocked} aria-describedby={importBlocked ? "import-disabled-reason" : undefined} onClick={() => void restore()}>{importing ? "Import wird ausgeführt …" : "Daten importieren"}</Button>
        </div>
        {importBlocked && <p id="import-disabled-reason" className="muted">{blockedReason}</p>}
      </div>
      {result && resultShown && <Notice tone="success" sticky onClose={() => setResultShown(false)}>{result}</Notice>}
      {importError && <Notice tone="error">
        <div className="grid gap-2 [&>*]:!my-0">
          <p>{importError.message}</p>
          {importError.code === "IMPORT_INTEGRITY_REFUSAL" && <>
            <p>Falls Sie Bereiche wiederherstellen und die Quellorganisation bereits gelöscht wurde, verwenden Sie dieselbe Anmeldeadresse wie das Administratorkonto, das die Bereiche angelegt hat.</p>
            <p>Im selbst gehosteten Betrieb gibt es keine Selbstregistrierung. Bitten Sie den Betreiber, eine leere Zielorganisation mit dem passenden Administratorkonto einzurichten.</p>
          </>}
        </div>
      </Notice>}
      {technicalDetails && <details className="min-w-0"><summary>Technische Details</summary><pre className="whitespace-pre-wrap break-all">{technicalDetails}</pre></details>}
    </div>}
    {organization && organization.deletion?.status !== "cooling_off" && <section aria-labelledby="organization-deletion-title" className="grid gap-4 border-t border-destructive/30 pt-6 [&>*]:!my-0">
      <div className="grid gap-2 [&>*]:!my-0">
        <h3 id="organization-deletion-title">Organisation löschen</h3>
        <p className="muted">Die Vorschau zeigt zuerst, was aufbewahrt werden muss. Erst nach Ihrer Bestätigung beginnt die siebentägige Widerrufsfrist.</p>
      </div>
      <OrganizationDeletion
        changed={refresh}
        download={() => download("preview")}
        exporting={busy}
        exportFeedback={<ExportFeedback outcome={exportOutcome?.source === "preview" ? exportOutcome : null} />}
        exceeded={exceeded}
      />
    </section>}
  </section>;
}
