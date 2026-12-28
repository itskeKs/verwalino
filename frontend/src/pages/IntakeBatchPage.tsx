import { headerRow } from "../lib/utils";
import { ListState } from "../components/ui/list-state";
import { FileName } from "../components/ui/file-name";
import { Notice } from "../components/ui/notice";
import { fileTypeLabel } from "../lib/invoiceDocumentFormat";
import { FileField } from "../components/ui/file-field";
import { countOf, formatDateTime, formatFileSize } from "../lib/format";
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAuth } from '../auth/useAuth';
import { intakeReviewContext, intakeSessionKey } from '../lib/intakeNavigation';
import './IntakeJourney.css';
import { ApiError } from '../api/client';
import { fileDigest, intakeApi, type IntakeBatch, type IntakeItem, type IntakeStatus } from '../api/intake';
import { AWAITS_SETUP, invoiceProcessingMessage } from '../lib/invoiceProcessing';
// The words for a file's status and stage are one table, which the row of a batch under „Meldungen“ reads too.
import { INTAKE_STAGE_LABELS as stageLabels, INTAKE_STATUS_LABELS as labels } from '../lib/intakeStages';

const explanations: Record<string, string> = {
  scanner_unavailable: 'Die Dateiprüfung ist derzeit nicht verfügbar. Die Datei bleibt gesperrt. Nach Behebung kann die Prüfung wiederholt werden.',
  scanner_timeout: 'Die Dateiprüfung hat zu lange gedauert. Ein erneuter Versuch ist möglich.',
  inspection_timeout: 'Die Prüfung wurde wegen Zeitüberschreitung beendet.',
  scanner_detected: 'Die Sicherheitsprüfung hat die Datei zurückgewiesen. Das Original bleibt gesperrt.',
  encrypted_pdf: 'Verschlüsselte PDFs können nicht verarbeitet werden. Bitte eine unverschlüsselte Fassung neu einreichen.',
  invalid_document: 'Die Datei ist beschädigt oder nicht lesbar. Bitte eine korrigierte Fassung neu einreichen.',
  mime_mismatch: 'Dateiinhalt und Dateityp stimmen nicht überein. Bitte die Datei prüfen und neu einreichen.',
  initiator_permission_changed: 'Die erforderlichen Rechte sind nicht mehr verfügbar oder die Verarbeitung wurde pausiert.',
  attempt_limit: 'Die Höchstzahl der Prüfversuche ist erreicht. Bitte die Ursache klären, bevor Sie einen neuen Eingang anlegen.',
  storage_integrity_mismatch: 'Das gespeicherte Original konnte nicht unverändert bestätigt werden. Bitte die Administration informieren.',
  stored_original_unavailable: 'Das gespeicherte Original ist derzeit nicht verfügbar.',
};
// The group a file is counted in. A file whose extraction waits for the organization's setup (AI import, confirmation, model or key) did not
// fail and is not blocked: it is received, kept, and can be requested again, so it is counted as "Empfangen", not as "Gesperrt / fehlgeschlagen".
const groupOf = (item: IntakeItem): IntakeStatus => item.status === 'failed' && item.stage === 'extraction' && item.error_code && AWAITS_SETUP.has(item.error_code) ? 'received' : item.status;
// The counts of the server with the files shown here moved to their group; a file that is not loaded yet is counted as the server counts it.
function countsOf(batch: IntakeBatch): Record<IntakeStatus, number> {
  const counts = { ...batch.counts };
  for (const item of batch.items) { const group = groupOf(item); if (group !== item.status) { counts[item.status] -= 1; counts[group] += 1; } }
  return counts;
}
// A file that failed in its extraction is explained from the one map of reasons (the models, their limits and the opt-in
// of the organization, issue #501); the codes above belong to the inspection of the file.
const explain = (item: IntakeItem) => !item.error_code ? null : item.stage === 'extraction' ? invoiceProcessingMessage('failed', item.error_code, 'inbox')
  : item.stage === 'split' ? invoiceProcessingMessage('awaiting_split', item.error_code, 'inbox')
  : explanations[item.error_code] ?? 'Die Verarbeitung konnte nicht abgeschlossen werden. Bitte den Verarbeitungsstand prüfen.';

/** The actions of one file in one row: `review` is the link that opens its documents, then download, upload and retry. */
function ItemActions({ item, batchId, refresh, disabled, review }: { item: IntakeItem; batchId: string; refresh: () => void; disabled: boolean; review: ReactNode }) {
  const [file, setFile] = useState<File | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const retry = useRef<{ key: string; body: { job_id: string; expected_fence: string; reason: string } } | null>(null);
  async function upload() {
    if (!file || busy) return;
    setBusy(true); setError(null);
    try {
      if (file.size !== item.content_byte_size || await fileDigest(file) !== item.content_sha256) {
        setError('Bitte genau die ursprünglich ausgewählte Datei verwenden. Für eine geänderte Fassung einen neuen Stapel anlegen.'); return;
      }
      await intakeApi.upload(batchId, item.client_item_key, file, item.mime_type); refresh();
    } catch { setError('Keine Empfangsbestätigung erhalten. Wiederholen Sie die Übertragung derselben Datei.'); }
    finally { setBusy(false); }
  }
  async function retryInspection() {
    if (busy || !reason.trim() || !item.job_id || !item.fence) return;
    retry.current ??= { key: crypto.randomUUID(), body: { job_id: item.job_id, expected_fence: item.fence, reason: reason.trim() } };
    setBusy(true); setSubmitted(true); setError(null);
    try { await intakeApi.retry(retry.current.body, retry.current.key); refresh(); }
    catch (failure) { setError(failure instanceof ApiError && [403, 404, 409].includes(failure.status)
      ? 'Der Prüfstand oder Ihre Berechtigung hat sich geändert. Bitte den Stapel aktualisieren.'
      : 'Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Prüfauftrag.'); }
    finally { setBusy(false); }
  }
  const download = !disabled && item.can_export ? item.original_id : null;
  if (!review && !download && !item.can_upload && !item.can_retry && !busy && !error) return null;
  return <fieldset disabled={disabled} className="min-w-0 grid gap-4">
    {item.can_upload && <label className="intake-filename">Fehlende Datei erneut auswählen: <FileName name={item.filename} /><FileField aria-label={`Fehlende Datei erneut auswählen: ${item.filename}`} disabled={busy} onChange={event => setFile(event.target.files?.[0] ?? null)} /></label>}
    {item.can_retry && <div className="select-caption-stack"><label className="block" htmlFor={`retry-${item.id}`}>Grund für die Wiederholung</label>
      <input id={`retry-${item.id}`} className="w-full rounded-md border border-input bg-background px-3 py-2 disabled:opacity-60" maxLength={1000} value={reason} disabled={busy || submitted} onChange={event => setReason(event.target.value)} /></div>}
    {(review || download || item.can_upload || item.can_retry) && <div className="actions">
      {review}
      {download && <a className="btn" href={intakeApi.content(download)}>Original herunterladen</a>}
      {item.can_upload && <button className="btn" disabled={busy || !file} onClick={() => void upload()}>Datei übertragen</button>}
      {item.can_retry && <button className="btn" disabled={busy || !reason.trim()} onClick={() => void retryInspection()}>{submitted ? 'Denselben Prüfauftrag wiederholen' : 'Prüfung erneut anfordern'}</button>}
    </div>}
    {busy && <p role="status">Auftrag läuft…</p>}
    {error && <p role="alert" className="error-text">{error}</p>}
  </fieldset>;
}

export function IntakeBatchPage() {
  const { batchId = '' } = useParams();
  return <BatchDetail key={batchId} batchId={batchId} />;
}

function BatchDetail({ batchId }: { batchId: string }) {
  const { session } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const context = intakeReviewContext(location.state, session);
  const returning = context?.batch?.id === batchId ? context : undefined;
  const returnFocus = useRef<HTMLAnchorElement>(null);
  const focused = useRef(false);
  const [batch, setBatch] = useState<IntakeBatch | null>(null);
  const [limit, setLimit] = useState(Math.min(200, Math.max(50, Math.ceil((returning?.batch?.position ?? 1) / 50) * 50)));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    setBusy(true); setError(null);
    intakeApi.get(batchId, limit, controller.signal).then(value => { if (!controller.signal.aborted) setBatch(value); })
      .catch(failure => { if (!controller.signal.aborted) {
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) setBatch(null);
        setError('Der aktuelle Stand konnte nicht geladen werden. Bitte Verbindung und Berechtigung prüfen und erneut laden.');
      } }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [batchId, limit, generation]);
  const active = !!batch && batch.counts.received + batch.counts.processing > 0;
  useEffect(() => {
    if (!active || error || busy) return;
    const timer = window.setTimeout(refresh, 3000);
    return () => window.clearTimeout(timer);
  }, [active, batch?.revision, generation, refresh, error, busy]);
  const counts = batch ? countsOf(batch) : null;
  function sourceContext(item: IntakeItem) {
    return { intakeReview: { ...(returning?.refId === item.document_ref_id ? returning : {}), refId: item.document_ref_id!,
      sessionKey: intakeSessionKey(session), batch: { id: batchId, position: item.position, filename: item.filename } } };
  }
  useEffect(() => {
    if (!busy && !error && returning && !focused.current && returnFocus.current) {
      returnFocus.current.focus(); focused.current = true;
    }
  }, [busy, error, returning]);
  return <div className="intake-journey min-w-0 grid gap-6">
    <p><Link className="list-back-link link" to="/posteingang">&larr; Zum Posteingang</Link></p>
    <header className={headerRow}><div className="grid gap-2"><h1>Dokumentenstapel</h1>
      <p>Der gespeicherte Stand bleibt auch nach dem Schließen dieses Tabs erhalten.</p></div>
      <button className="btn" disabled={busy} onClick={refresh}>Stand aktualisieren</button></header>
    <ListState flush loading={busy} error={error && batch ? error + ' Die angezeigten Daten stammen vom letzten erfolgreichen Abruf.' : error}
      retry={refresh} empty={batch?.items.length === 0 ? "Keine Dateien vorhanden." : null} />
    {batch && counts && <>
      <section className="grid grid-cols-2 gap-4 md:grid-cols-3" aria-label="Verarbeitungsstand">
        {(Object.keys(labels) as IntakeStatus[]).map(status => <div className="card min-w-0 grid gap-2 content-start" key={status}><p className="text-2xl font-semibold">{counts[status]}</p><p>{labels[status]}</p></div>)}
      </section>
      <p>Nach der Dateiprüfung werden die Belege vorbereitet und ausgelesen; ein Original mit mehreren Seiten erst, wenn Sie unter „Belege und Vorschläge“ bestätigt haben, wie es aufgeteilt ist. „Zur Sichtung“ zeigt ungeprüfte Vorschläge und bestätigt keine Kosten, Zuordnung oder Abrechnung.</p>
      <p className="intake-context">Eingang vom {formatDateTime(batch.created_at)} · {countOf(batch.item_count, 'Datei', 'Dateien')}</p>
      <div className="grid gap-4">{batch.items.map(item => <article className="card min-w-0 grid gap-4" key={item.id}>
        <div className="flex flex-wrap items-start justify-between gap-2"><div className="min-w-0 max-w-full grid gap-2"><p>Datei {item.position} von {batch.item_count}</p><h2 className="intake-filename"><FileName name={item.filename} /></h2></div><span className="badge">{labels[groupOf(item)]}</span></div>
        <p className="text-sm">{formatFileSize(item.content_byte_size)} · {fileTypeLabel(item.mime_type)}</p>
        {item.stage && <p>{stageLabels[item.stage]}{item.logical_counts?.total > 0 && ` · ${countOf(item.logical_counts.total, 'Beleg', 'Belege')}, ${item.logical_counts.review} zur Sichtung`}</p>}
        {explain(item) && <Notice tone={groupOf(item) === 'failed' ? 'error' : 'info'}>{explain(item)}</Notice>}
        <ItemActions key={`${item.id}:${item.fence ?? 'waiting'}`} item={item} batchId={batchId} refresh={refresh} disabled={busy || !!error}
          review={!busy && !error && item.document_ref_id && <Link className="btn" ref={returning?.refId === item.document_ref_id ? returnFocus : undefined} to={`/posteingang/belege/${item.document_ref_id}`} state={sourceContext(item)} onClick={event => {
            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            try {
              // Remember the originating file on this history entry for Browser Back.
              void Promise.resolve(navigate(location.pathname + location.search, { replace: true, state: sourceContext(item), preventScrollReset: true })).catch(() => undefined);
            } catch { /* Opening the source still works. */ }
          }}>Belege und Vorschläge ansehen</Link>} />
      </article>)}</div>
      {batch.next_cursor && <button className="btn" disabled={busy} onClick={() => setLimit(value => Math.min(200, value + 50))}>Weitere Dateien</button>}
    </>}
  </div>;
}
