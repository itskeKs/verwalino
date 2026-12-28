import { useEffect, useRef, useState } from "react";
import { api, ApiError, errorMessage } from "../api/client";
import { countOf } from "../lib/format";
import { BreakableText } from "./ui/BreakableText";
import { FileName } from "./ui/file-name";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

export function FinancialCoverageReview({ kind, subjectId, values, blocked, onSaved, formatError }: {
  kind: "settlement" | "economic_plan"; subjectId: string; values: object;
  /** Why the values cannot be saved (an amount that is no amount): shown instead of sending them. */
  blocked?: string | null;
  onSaved?: () => void;
  formatError?: (error: unknown, fallback: string) => string;
}) {
  const [reason, setReason] = useState("");
  const [confirmedValues, setConfirmedValues] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [savedValues, setSavedValues] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sources, setSources] = useState<{ id: string; original_filename: string | null; document_number: string | null; version: number }[]>([]);
  const [selectedSources, setSelectedSources] = useState<string[]>([]);
  const [cursor, setCursor] = useState<string | null>(null); const [sourcesLoaded, setSourcesLoaded] = useState(false);
  const [loadingSources, setLoadingSources] = useState(false); const sourceRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    sourceRequest.current?.abort(); setSources([]); setSelectedSources([]); setSourcesLoaded(false); setCursor(null); setLoadingSources(false);
    return () => sourceRequest.current?.abort();
  }, [kind, subjectId]);
  const fingerprint = JSON.stringify({ kind, subjectId, values, reason, selectedSources });
  const complete = confirmedValues === fingerprint;
  async function loadSources(after: string | null = null) {
    sourceRequest.current?.abort(); const controller = new AbortController(); sourceRequest.current = controller;
    setLoadingSources(true); setError(null);
    if (!after) { setSources([]); setSelectedSources([]); setConfirmedValues(null); setSavedValues(null); setCursor(null); setSourcesLoaded(false); }
    try {
      const result = await api.get<{ items: typeof sources; next_cursor: string | null }>(`/api/financial-input-coverage/source-options?subject_kind=${kind}&subject_id=${encodeURIComponent(subjectId)}${after ? `&after=${encodeURIComponent(after)}` : ''}`, { signal: controller.signal });
      if (!controller.signal.aborted) { setSources(previous => after ? [...previous, ...result.items] : result.items); setCursor(result.next_cursor); setSourcesLoaded(true); }
    } catch (failure) {
      if (!controller.signal.aborted) {
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) {
          setSources([]); setSelectedSources([]); setConfirmedValues(null); setSavedValues(null); setCursor(null); setSourcesLoaded(false);
        }
        setError('Freigegebene Belege derzeit nicht verfügbar. Bitte erneut laden.');
      }
    }
    finally { if (!controller.signal.aborted) setLoadingSources(false); }
  }
  async function save() {
    if (busy || loadingSources || !complete || !reason.trim()) return;
    if (blocked) { setError(blocked); return; }
    setBusy(true); setError(null);
    try {
      await api.post("/api/financial-input-coverage", { subject_kind: kind, subject_id: subjectId,
        values, reason, confirmed_complete: true, source_document_ids: selectedSources });
      setSavedValues(fingerprint);
      onSaved?.();
    } catch (err) { setError(formatError ? formatError(err, "Datengrundlage konnte nicht gespeichert werden. Bitte erneut versuchen.") : errorMessage(err)); }
    finally { setBusy(false); }
  }
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Datengrundlage bestätigen">
    <h2>Datengrundlage bestätigen</h2>
    <p>Fehlende Werte sind unbekannt. Auch 0,00 und leere Listen benötigen eine vollständige Prüfung für den Abrechnungszeitraum.</p>
    <label className="select-caption-stack">Grundlage der Prüfung<textarea value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Zum Beispiel: Kontoauszüge Januar bis Dezember vollständig geprüft" /></label>
    <div className="grid min-w-0 gap-4 [&>*]:!my-0">
      <div className="actions">
        <button className="btn" disabled={busy || loadingSources} onClick={() => void loadSources()}>Freigegebene Belege auswählen</button>
      </div>
      {loadingSources && <ListState loading error={null} empty={null} />}
      {sourcesLoaded && <fieldset disabled={busy || loadingSources} className="grid min-w-0 gap-4 [&>*]:!my-0 [&>legend]:!mb-2"><legend>Geprüfte Belege im Nachweis</legend>
        {sources.length === 0 && <p>Keine freigegebenen Belege für diesen Vorgang verfügbar.</p>}
        {sources.map(source => <div key={source.id} className="financial-source-row flex min-w-0 items-start gap-2">
          <label className="choice-hang"><input type="checkbox" aria-label={`${source.document_number || source.original_filename || 'Freigegebener Beleg'} · Version ${source.version}`} checked={selectedSources.includes(source.id)} onChange={event => setSelectedSources(previous => event.target.checked ? [...previous, source.id] : previous.filter(id => id !== source.id))} /><span className="min-w-0">{source.document_number ? <BreakableText>{source.document_number}</BreakableText> : source.original_filename ? <FileName name={source.original_filename} /> : 'Freigegebener Beleg'} · Version {source.version}</span></label>
          <a className="link inline-flex min-h-11 shrink-0 items-center" href={`/belege/${source.id}`} target="_blank" rel="noreferrer">Beleg öffnen</a>
        </div>)}
      </fieldset>}
      {cursor && <div className="actions">
        <button className="btn" disabled={busy || loadingSources} onClick={() => void loadSources(cursor)}>Weitere Belege laden</button>
      </div>}
      {selectedSources.length > 0 && <p>{countOf(selectedSources.length, "Belegnachweis", "Belegnachweise")} ausgewählt.</p>}
    </div>
    <label className="choice-hang"><input type="checkbox" checked={complete} onChange={(e) => setConfirmedValues(e.target.checked ? fingerprint : null)} /><span>Alle angezeigten Beträge und Listen sind vollständig geprüft, einschließlich bestätigter Nullbeträge.</span></label>
    <div className="actions">
      <button className="btn" disabled={busy || loadingSources || !complete || !reason.trim()} onClick={save}>Datengrundlage speichern</button>
    </div>
    {savedValues === fingerprint && <Notice tone="success" confirmation onClose={() => setSavedValues(null)}>Prüfung gespeichert. Geänderte Zahlungen oder Stammdaten erfordern eine neue Prüfung.</Notice>}
    {error && <Notice tone="error">{error}</Notice>}
  </section>;
}
