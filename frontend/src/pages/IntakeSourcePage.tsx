import { headerRow } from "../lib/utils";
import { ListState } from "../components/ui/list-state";
import { FileName } from "../components/ui/file-name";
import { Notice } from "../components/ui/notice";
import { formatVatRate } from "../lib/invoiceDocumentFormat";
import { categoryLabel } from "../lib/domainLabels";
import { Select } from "../components/ui/select";
import { formatDate, formatDateTime, formatDecimalMoney, shown } from "../lib/format";
import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { AssignmentPanel } from '../components/intake/AssignmentPanel';
import { IntakeModelUsage } from '../components/intake/IntakeModelUsage';
import { SourcePartitionPanel } from '../components/intake/SourcePartitionPanel';
import { ApiError } from '../api/client';
import { listCostCategories } from '../api/endpoints';
import { extractionApi, type ExtractionRevision, type ExtractionStatus, type FieldEvidence, type LogicalDocument } from '../api/intake';
import { useAuth } from '../auth/useAuth';
import { intakeReviewContext, intakeSessionKey, type IntakeReviewContext, type PartitionDraft } from '../lib/intakeNavigation';
import './IntakeJourney.css';
import { AWAITS_SETUP, invoiceProcessingMessage } from '../lib/invoiceProcessing';
import { BreakableText } from "../components/ui/BreakableText";

const fieldLabels: Record<string, string> = { vendor_name: 'Aussteller', document_number: 'Belegnummer', invoice_date: 'Rechnungsdatum',
  gross_amount: 'Bruttobetrag', vat_amount: 'Umsatzsteuerbetrag', vat_rate: 'Umsatzsteuersatz', service_period_from: 'Leistungszeitraum von',
  service_period_to: 'Leistungszeitraum bis', suggested_category_code: 'Vorgeschlagene Kostenart' };
const statuses: Record<string, string> = { queued: 'Wartet auf Auswertung', running: 'Auswertung läuft', succeeded: 'Vorschläge verfügbar',
  needs_review: 'Unvollständige Vorschläge', unavailable: 'Auswertung nicht möglich', timeout: 'Zeitüberschreitung', failed: 'Verarbeitung fehlgeschlagen',
  canceled: 'Verarbeitung abgebrochen', blocked: 'Verarbeitung gesperrt', unsupported: 'Dokument nicht unterstützt',
  awaiting_split: 'Wartet auf die Aufteilung' };
// How the page a passage stands on was read: its own text layer, the organization's document reading model, or (results of earlier releases) text recognition.
const readAs: Record<string, string> = { text_layer: 'PDF-Text', reading_model: 'vom Lesemodell gelesen', ocr: 'Texterkennung (frühere Version)', xml: 'Strukturiertes Feld' };
const processingLabel = (status: ExtractionStatus) => status.status === 'awaiting_split' && status.error_code === 'not_in_split'
  ? 'Nicht Teil der Aufteilung' : statuses[status.status] ?? 'Verarbeitungsstand unbekannt';
const MODEL_RESULT = 'intake-model-v1';
// The project's display formats for the values of a proposal, as the invoice page shows them (`shown` keeps a value a format cannot read as it is stored).
const valueFormats: Record<string, (value: string) => string> = { invoice_date: formatDate, service_period_from: formatDate, service_period_to: formatDate,
  gross_amount: formatDecimalMoney, vat_amount: formatDecimalMoney, vat_rate: formatVatRate };

/** The names of the cost categories by code: a proposal holds the code, the screen shows the name. An unknown category has a German fallback. */
function useCategoryNames(): Map<string, { label: string }> {
  const [names, setNames] = useState<Map<string, { label: string }>>(() => new Map());
  useEffect(() => {
    let alive = true;
    listCostCategories().then(categories => { if (alive) setNames(new Map(categories.map(category => [category.code, category]))); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  return names;
}

/** What happened to an attempt and what the user can do, from the one map of reasons; nothing while nothing went wrong. */
function Outcome({ status, code }: { status: string; code: string | null }) {
  const message = invoiceProcessingMessage(status, code, 'inbox');
  const waiting = status === 'awaiting_split' || (code && AWAITS_SETUP.has(code));
  return message ? <Notice tone={waiting ? 'info' : status === 'needs_review' ? 'warning' : 'error'}>{message}</Notice> : null;
}

function Location({ field, byModel }: { field: FieldEvidence; byModel: boolean }) {
  // A model names the page and the passage it found a value on; only what stands on that page of this document is a Fundstelle.
  if (field.locator_status === 'unlocated') return <p>{byModel ? 'Keine Fundstelle bestätigt: Das Modell hat keine Seite und Textstelle genannt, die sich in diesem Beleg nachweisen lässt.' : 'Keine eindeutige Fundstelle ermittelt.'}</p>;
  return <>
    <p>{field.page_number !== null ? `Fundstelle auf Seite ${field.page_number}` : 'Fundstelle im XML'} · {readAs[field.method] ?? 'PDF-Text'}</p>
    <blockquote className="border-l-2 border-border pl-3 whitespace-pre-wrap"><BreakableText>{field.quotation ?? ''}</BreakableText></blockquote>
    {field.xml_path && <details><summary className="cursor-pointer">XML-Fundstelle anzeigen</summary><div className="grid min-w-0 gap-4"><code className="block break-all text-sm">{field.xml_path}</code></div></details>}
  </>;
}
const inputClass = 'w-full rounded-md border border-input bg-background px-3 py-2 disabled:opacity-60';
const denied = (failure: unknown) => failure instanceof ApiError && [401, 403, 404].includes(failure.status);
const range = (document: LogicalDocument) => document.page_start === null ? 'Gesamtes XML-Dokument'
  : document.page_start === document.page_end ? `Seite ${document.page_start}` : `Seiten ${document.page_start}–${document.page_end}`;

function Proposals({ document, onDenied, parentBusy, parentGeneration, focusExtraction }: { focusExtraction?: string; document: LogicalDocument; onDenied: () => void; parentBusy: boolean; parentGeneration: number }) {
  const [view, setView] = useState<{ status: ExtractionStatus; revisions: ExtractionRevision[] } | null>(null);
  const categoryNames = useCategoryNames();
  const displayed = (field: FieldEvidence) => shown(field.value, field.field_name === 'suggested_category_code'
    ? code => categoryLabel(categoryNames.get(code)) : valueFormats[field.field_name] ?? (value => value));
  const [generation, setGeneration] = useState(0);
  const [busy, setBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reason, setReason] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const pending = useRef<{ key: string; body: { expected_fence: string; reason: string } } | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true); setError(null);
    Promise.all([extractionApi.status(document.id, controller.signal), extractionApi.history(document.document_ref_id, document.id, controller.signal)])
      .then(async ([status, history]) => {
        const ids = history.items.map(row => row.id);
        if (focusExtraction && !ids.includes(focusExtraction)) ids.push(focusExtraction);
        const revisions = await Promise.all(ids.map(id => extractionApi.revision(id, controller.signal)));
        if (focusExtraction && !revisions.some(row => row.id === focusExtraction && row.logical_document_id === document.id && row.document_ref_id === document.document_ref_id)) {
          throw new ApiError(422, 'Pinned extraction does not belong to this source');
        }
        if (!controller.signal.aborted) {
          setView({ status, revisions });
          if (pending.current && status.fence !== pending.current.body.expected_fence) {
            pending.current = null; setSubmitted(false); setReason('');
          }
        }
      }).catch(failure => { if (!controller.signal.aborted) {
        setView(null); setError(failure instanceof ApiError && failure.status === 422 ? 'Der verknüpfte Extraktionsstand gehört nicht zu diesem Beleg.' : 'Der aktuelle Stand ist nicht verfügbar. Bitte erneut laden.');
        if (denied(failure)) onDenied();
      } }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [document.id, document.document_ref_id, generation, parentGeneration, onDenied, focusExtraction]);
  const active = view?.status.status === 'queued' || view?.status.status === 'running';
  // What happened and what to do, from the one map of reasons. The newest attempt shows its own reason with its result below;
  // the state of the document is explained here when no attempt shows it (a run that is not finished, or no attempt of its own).
  const newest = view?.revisions[0];
  const showStatusReason = !!view && !(newest && newest.status === view.status.status && newest.error_code === view.status.error_code);
  useEffect(() => {
    if (!active || busy || parentBusy || sending || error) return;
    const timer = window.setTimeout(refresh, 3000); return () => window.clearTimeout(timer);
  }, [active, busy, parentBusy, sending, error, refresh, generation]);
  async function retry() {
    if (busy || parentBusy || sending || !view?.status.can_retry || !view.status.fence || !reason.trim()) return;
    pending.current ??= { key: crypto.randomUUID(), body: { expected_fence: view.status.fence, reason: reason.trim() } };
    setSending(true); setSubmitted(true); setError(null);
    try { await extractionApi.retry(document.id, pending.current.body, pending.current.key); if (alive.current) refresh(); }
    catch (failure) {
      if (!alive.current) return;
      if (denied(failure)) { setView(null); onDenied(); }
      else setError(failure instanceof ApiError && failure.status === 409 ? 'Der Verarbeitungsstand hat sich geändert. Bitte erneut laden.'
        : 'Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Auftrag.');
    } finally { if (alive.current) setSending(false); }
  }
  return <section className="min-w-0 grid gap-4" aria-label="Extraktionsvorschläge">
    <div className={headerRow}><h2>{range(document)}</h2>
      <button className="btn" disabled={busy || parentBusy || sending} onClick={refresh}>Vorschläge aktualisieren</button></div>
    <ListState flush loading={busy} error={error} retry={refresh}
      empty={view?.revisions.length === 0 ? "Es liegt noch kein Extraktionsergebnis vor." : null} />
    {view && <>
      {focusExtraction && <p>Der Extraktionsstand dieses Klärungsfalls ist in der Historie markiert. Neue Vorschläge verwenden weiterhin die neueste Grundlage.</p>}
      <p>{`${processingLabel(view.status)}${view.status.attempt_number > 0 ? ` · Versuch ${view.status.attempt_number} von höchstens 3` : ''}`}</p>
      {showStatusReason && <Outcome status={view.status.status} code={view.status.error_code} />}
      <IntakeModelUsage logicalId={document.id} state={`${view.status.status}:${view.status.attempt_number}`} />
      {view.status.can_retry && <fieldset disabled={busy || parentBusy || sending} className="card min-w-0 grid gap-2">
        <div className="select-caption-stack"><label htmlFor="extraction-retry-reason">Grund für die erneute Auswertung</label>
        <input id="extraction-retry-reason" className={inputClass} maxLength={1000} value={reason} disabled={submitted} onChange={event => setReason(event.target.value)} /></div>
        <div className="actions"><button className="btn" disabled={!reason.trim()} onClick={() => void retry()}>{submitted ? 'Denselben Auftrag wiederholen' : 'Auswertung erneut anfordern'}</button></div>
      </fieldset>}
      {view.revisions.map((revision, index) => <details key={revision.id} className="card min-w-0" open={revision.id === focusExtraction || (!focusExtraction && index === 0)}>
        <summary className="cursor-pointer">{revision.id === focusExtraction ? 'Grundlage des Klärungsfalls · ' : ''}{index === 0 ? 'Neuester Versuch' : 'Früherer Versuch'} · {statuses[revision.status] ?? 'Verarbeitungsstand unbekannt'} · {formatDateTime(revision.created_at)}</summary><div className="grid min-w-0 gap-4">
        <Outcome status={revision.status} code={revision.error_code} />
        {!revision.fields.length && <p>Dieser Versuch enthält keine Feldvorschläge. Frühere Ergebnisse bleiben in der Historie erhalten.</p>}
        <div className="grid min-w-0 gap-4 lg:grid-cols-2">{revision.fields.map(field => {
          const value = displayed(field);
          const money = valueFormats[field.field_name] === formatDecimalMoney && value !== field.value;
          return <article key={field.field_name} className="min-w-0 rounded-md border border-border p-3 grid gap-2 content-start">
            <h3>{fieldLabels[field.field_name] ?? 'Weiteres Feld'}</h3>
            <p className={money ? 'font-semibold whitespace-nowrap' : 'font-semibold'}>{money ? value : <BreakableText>{value ?? ''}</BreakableText>}</p>
            {field.confidence !== null && <p className="text-sm">Extraktionssicherheit: {Math.round(Number(field.confidence) * 100)} % · ungeprüft</p>}
            <Location field={field} byModel={revision.processor_version === MODEL_RESULT} />
          </article>;
        })}</div>
      </div></details>)}
    </>}
    <AssignmentPanel extraction={view?.revisions[0] ?? null} logicalId={document.id} refId={document.document_ref_id} extractionId={view?.revisions[0]?.id ?? null}
      evidenceReady={!!view && view.revisions[0]?.payload != null && ['succeeded', 'needs_review'].includes(view.revisions[0]?.status ?? '')} parentBusy={busy || parentBusy || !!error}
      parentGeneration={parentGeneration} onDenied={onDenied} />
  </section>;
}

export function IntakeSourcePage() {
  const { documentRefId = '' } = useParams();
  const [params] = useSearchParams();
  const logical = params.get('logical_document_id') ?? ''; const extraction = params.get('extraction_revision_id') ?? '';
  const { session } = useAuth();
  return <Source key={`${intakeSessionKey(session)}:${documentRefId}:${logical}:${extraction}`} refId={documentRefId} initialLogical={logical} focusExtraction={extraction} />;
}

function Source({ refId, initialLogical, focusExtraction }: { refId: string; initialLogical: string; focusExtraction: string }) {
  const [, setParams] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const { session } = useAuth();
  const context = intakeReviewContext(location.state, session);
  const review = context?.refId === refId ? context : undefined;
  const [reading, setReading] = useState<IntakeReviewContext>(review ?? { refId, sessionKey: intakeSessionKey(session) });
  const replaceReview = useCallback((state: { intakeReview: IntakeReviewContext } | null) => {
    try {
      // The local editor and API commands stay usable if the browser refuses a history write.
      void Promise.resolve(navigate(location.pathname + location.search, { replace: true, state, preventScrollReset: true })).catch(() => undefined);
    } catch { /* The in-memory context still supports explicit return. */ }
  }, [navigate, location.pathname, location.search]);
  function persist(change: Partial<IntakeReviewContext>) {
    const next = { ...reading, ...change };
    setReading(next);
    replaceReview({ intakeReview: next });
  }
  function changeDraft(draft: PartitionDraft | null) { persist({ draft }); }
  const [documents, setDocuments] = useState<LogicalDocument[] | null>(null);
  const [selected, setSelected] = useState(initialLogical || review?.selected || '');
  const [generation, setGeneration] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const onDenied = useCallback(() => {
    setReading(previous => ({ refId, sessionKey: previous.sessionKey }));
    replaceReview(null);
    setDocuments(null); setError('Das Original ist nicht mehr zugänglich. Bitte Berechtigung und Verbindung prüfen.');
  }, [refId, replaceReview]);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true); setError(null);
    extractionApi.children(refId, controller.signal).then(result => { if (!controller.signal.aborted) {
      if (initialLogical && !result.items.some(item => item.id === initialLogical)) { setDocuments(null); setError('Der verknüpfte Teilbeleg gehört nicht zu diesem Original oder ist nicht zugänglich.'); return; }
      setDocuments(result.items); setSelected(previous => result.items.some(item => item.id === previous) ? previous : initialLogical || result.items[0]?.id || '');
    } }).catch(failure => { if (!controller.signal.aborted) { if (denied(failure)) onDenied(); else setError('Belege nicht verfügbar. Bitte Berechtigung und Verbindung prüfen.'); } })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [refId, generation, initialLogical, onDenied]);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  const document = documents?.find(item => item.id === selected);
  return <div className="intake-journey min-w-0 grid gap-6">
    <p>{review?.batch && !error ? <Link className="list-back-link link" to={`/posteingang/${review.batch.id}`} state={{ intakeReview: reading }}>&larr; Zum Dokumentenstapel</Link>
      : <Link className="list-back-link link" to="/posteingang">&larr; Zum Posteingang</Link>}</p>
    <header className={headerRow}><div className="grid gap-2"><h1>Belege und Vorschläge</h1>
      <p>Aus dem Original erkannte Werte und ihre Fundstellen.</p></div><button className="btn" disabled={busy} onClick={() => setGeneration(value => value + 1)}>Belege aktualisieren</button></header>
    {review?.batch && !busy && !error && documents && <p className="intake-context intake-filename">Dokumentenstapel · Datei {review.batch.position} · <FileName name={review.batch.filename} /></p>}
    <p>Alle Vorschläge sind ungeprüft. Fundstellen helfen bei der Sichtung; sie bestätigen keine Kosten, Zuordnung oder Vollständigkeit.</p>
    <ListState flush loading={busy} error={error} retry={refresh}
      empty={documents?.length === 0 ? "Die Dokumentvorbereitung ist noch nicht abgeschlossen. Bitte den Stand erneut laden." : null} />
    <div hidden={busy || !!error || !documents?.length} className="grid gap-6">
    {!!documents?.length && <div className="max-w-xl grid gap-4"><div className="select-caption-stack"><label htmlFor="logical-source">Beleg auswählen</label>
      <Select id="logical-source" className="w-full select-padded" value={selected} disabled={busy} onChange={event => {
        const value = event.target.value;
        if (initialLogical || focusExtraction) {
          const next = { ...reading, selected: value };
          setParams({ logical_document_id: value }, { state: { intakeReview: next }, preventScrollReset: true });
        } else { setSelected(value); persist({ selected: value }); }
      }}>
        {documents.map((item, index) => <option key={item.id} value={item.id}>Beleg {index + 1} · {range(item)}</option>)}
      </Select></div>
      {document && <p>{document.origin === 'inspection' ? 'Gesamtbeleg vorgeschlagen' : 'Manuell abgegrenzt'}</p>}</div>}
    {!!documents?.length && <SourcePartitionPanel refId={refId} documents={documents} parentBusy={busy || !!error} parentGeneration={generation} onDenied={onDenied} onCreated={refresh} selectedDocument={document} initialDraft={review?.draft} onDraftChange={changeDraft} />}
    {document && <Proposals key={document.id} document={document} focusExtraction={focusExtraction || undefined} onDenied={onDenied} parentBusy={busy || !!error} parentGeneration={generation} />}
    </div>
  </div>;
}
