import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, uploadFormData } from "../api/client";
import { Button } from "./ui/button";
import { Card, CardContent, CardHeader } from "./ui/card";
import { Input } from "./ui/input";
import { ImportCapacityNotice } from "./ImportCapacityNotice";
import { OrganizationDeletion } from "./OrganizationDeletion";
import { readExceededLimits, type ExceededLimit } from "../lib/importCapacity";
import { lifecycleChanged, type OrganizationLifecycle } from "../api/organizationLifecycle";

type ExportSource = "card" | "preview";
type ExportOutcome = { source: ExportSource } & (
  { status: "preparing" | "handed-off" } | { status: "failed"; message: string }
);

function ExportFeedback({ outcome }: { outcome: ExportOutcome | null }) {
  const handedOff = outcome?.status === "handed-off";
  const preparing = outcome?.status === "preparing";
  return <>
    <p role={preparing || handedOff ? "status" : undefined} aria-live="polite" aria-atomic="true" className={handedOff ? "break-words text-sm" : "sr-only"}>
      {preparing && "Export wird vorbereitet …"}
      {handedOff && "Das Archiv wurde zum Download an Ihren Browser übergeben."}
    </p>
    {outcome?.status === "failed" && <p role="alert" className="break-words text-sm text-destructive">{outcome.message}</p>}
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
      if (fileInput.current) fileInput.current.value = "";
      setFile(null);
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

  const technicalDetails = importError && [
    importError.code ? `Fehlercode: ${importError.code}` : undefined,
    importError.technicalDetails,
  ].filter(Boolean).join("\n\n");

  return <Card role="region" aria-labelledby="organization-data-title">
    <CardHeader><h2 id="organization-data-title" tabIndex={-1} className="text-base font-semibold">Organisationsdaten</h2></CardHeader>
    <CardContent className="space-y-4">
      <p className="text-sm text-muted-foreground">Der Export enthält die für Sie freigegebenen Daten und Originaldokumente. Daten mit eingeschränkten Freigaben können fehlen. Bewahren Sie das Archiv geschützt auf.</p>
      {lifecycleError && <p role="alert" className="text-sm text-destructive">Organisationsstatus konnte nicht geladen werden.</p>}
      <div className="space-y-2">
        <Button type="button" variant="outline" size="lg" disabled={busy || importing} onClick={() => void download("card")}>
          {busy ? "Export wird vorbereitet …" : "Daten exportieren"}
        </Button>
        <ExportFeedback outcome={exportOutcome} />
      </div>
      <ImportCapacityNotice limits={exceeded} />
      {organization?.import_available && organization.deletion?.status !== "cooling_off" && <div className="space-y-3 border-t pt-4">
        <p className="text-sm text-muted-foreground">Importieren Sie ein Verwalino-Exportarchiv. Der Import ist nur in eine leere Organisation möglich. Fehlende Abhängigkeiten oder ungültige Prüfsummen verhindern den gesamten Import.</p>
        <label className="block space-y-2 text-sm">Exportarchiv<Input ref={fileInput} type="file" accept=".tar.gz,application/gzip" onChange={event => setFile(event.target.files?.[0] ?? null)} disabled={importing || result !== null} /></label>
        <Button type="button" variant="outline" size="lg" disabled={!file || importing || busy || result !== null} onClick={() => void restore()}>{importing ? "Import wird ausgeführt …" : "Daten importieren"}</Button>
        <p role={result ? "status" : undefined} aria-live="polite" aria-atomic="true" className={result ? "break-words rounded-md border border-border bg-secondary/40 p-3 text-sm font-medium" : "sr-only"}>{result}</p>
        {importError && <div role="alert" className="space-y-2 break-words text-sm text-destructive">
          <p>{importError.message}</p>
          {importError.code === "IMPORT_INTEGRITY_REFUSAL" && <>
            <p>Falls Sie Bereiche wiederherstellen und die Quellorganisation bereits gelöscht wurde, verwenden Sie dieselbe Anmeldeadresse wie das Administratorkonto, das die Bereiche angelegt hat.</p>
            <p>Im selbst gehosteten Betrieb gibt es keine Selbstregistrierung. Bitten Sie den Betreiber, eine leere Zielorganisation mit dem passenden Administratorkonto einzurichten.</p>
          </>}
        </div>}
        {technicalDetails && <details className="min-w-0 text-sm"><summary className="cursor-pointer">Technische Details</summary><pre className="whitespace-pre-wrap break-all">{technicalDetails}</pre></details>}
      </div>}
      {organization && organization.deletion?.status !== "cooling_off" && <section aria-labelledby="organization-deletion-title" className="space-y-3 border-t border-destructive/30 pt-4">
        <h3 id="organization-deletion-title" className="text-sm font-semibold">Organisation löschen</h3>
        <p className="text-sm text-muted-foreground">Die Vorschau zeigt zuerst, was aufbewahrt werden muss. Erst nach Ihrer Bestätigung beginnt die siebentägige Widerrufsfrist.</p>
        <OrganizationDeletion
          changed={refresh}
          download={() => download("preview")}
          exporting={busy}
          exportFeedback={<ExportFeedback outcome={exportOutcome?.source === "preview" ? exportOutcome : null} />}
          exceeded={exceeded}
        />
      </section>}
    </CardContent>
  </Card>;
}
