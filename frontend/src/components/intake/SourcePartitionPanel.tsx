import { Notice } from "../ui/notice";
import { headerRow } from "../../lib/utils";
import { ListState } from "../ui/list-state";
import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { intakeApi, partitionApi, type LogicalDocument, type PartitionReview, type PartitionState } from '../../api/intake';
import type { PartitionDraft } from '../../lib/intakeNavigation';
import { VisualExtractPanel } from './VisualExtractPanel';
import { BreakableText } from "../ui/BreakableText";

const inputClass = 'w-full rounded-md border border-input bg-background px-3 py-2 disabled:opacity-60';
const denied = (failure: unknown) => failure instanceof ApiError && [401, 403, 404].includes(failure.status);
const range = (document: LogicalDocument) => document.page_start === null ? 'Gesamtes XML-Dokument' : document.page_start === document.page_end
  ? `Seite ${document.page_start}` : `Seiten ${document.page_start}–${document.page_end}`;
type Draft = PartitionDraft & { acknowledged: boolean };
const draftFrom = (state: PartitionState): Draft => ({ expected: state.current?.id ?? null, selected: state.current?.logical_document_ids ?? [], reason: '', acknowledged: false });

type Props = { refId: string; documents: LogicalDocument[]; parentBusy: boolean; parentGeneration: number; onDenied: () => void; onCreated: () => void; selectedDocument?: LogicalDocument; initialDraft?: PartitionDraft | null; onDraftChange?: (draft: PartitionDraft | null) => void };

export function SourcePartitionPanel({ refId, documents, parentBusy, parentGeneration, onDenied, onCreated, selectedDocument, initialDraft, onDraftChange }: Props) {
  const [state, setState] = useState<PartitionState | null>(null);
  const [original, setOriginal] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(initialDraft ? { ...initialDraft, acknowledged: false } : null);
  const [inspecting, setInspecting] = useState(false);
  const inspectButton = useRef<HTMLButtonElement>(null);
  const sourceHeading = useRef<HTMLHeadingElement>(null);
  const focusReturn = useRef(false);
  useEffect(() => {
    if (inspecting) sourceHeading.current?.focus();
    else if (focusReturn.current) { inspectButton.current?.focus(); focusReturn.current = false; }
  }, [inspecting]);
  function updateDraft(value: Draft | null) {
    setDraft(value); onDraftChange?.(value ? { expected: value.expected, selected: value.selected, reason: value.reason, pendingKey: value.pendingKey } : null);
  }
  const [generation, setGeneration] = useState(0);
  const [busy, setBusy] = useState(false);
  const [sending, setSending] = useState(false);
  const [rangeBusy, setRangeBusy] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<number | null>(null);
  const pending = useRef<{ key: string; body: PartitionReview; expected: string | null } | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const refresh = useCallback(() => setGeneration(value => value + 1), []);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true);
    Promise.all([partitionApi.get(refId, controller.signal), partitionApi.original(refId, controller.signal)])
      .then(([value, source]) => { if (!controller.signal.aborted) {
        setState(value); setOriginal(source.source_kind === 'intake_original' ? source.source_id : null);
        setDraft(previous => previous ?? draftFrom(value));
      } }).catch(failure => { if (!controller.signal.aborted) {
        setState(null); setOriginal(null); setError('Die Aufteilung ist derzeit nicht verfügbar. Bitte erneut laden.');
        if (denied(failure)) onDenied();
      } }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [refId, generation, parentGeneration, onDenied]);
  const stale = conflict || !!state && !!draft && (state.current?.id ?? null) !== draft.expected;
  const selected = documents.filter(item => draft?.selected.includes(item.id));
  const pages = documents[0]?.verified_page_count;
  const needsDivision = pages != null && pages > 1;
  const coverage = pages === null ? [] : Array.from({ length: pages }, (_, index) => {
    const page = index + 1;
    const count = selected.filter(item => item.page_start !== null && item.page_end !== null && item.page_start <= page && item.page_end >= page).length;
    return { page, count };
  });
  const problems: { first: number; last: number; missing: boolean }[] = [];
  for (const { page, count } of coverage) {
    if (count === 1) continue;
    const missing = count === 0;
    const previous = problems.at(-1);
    if (previous?.last === page - 1 && previous.missing === missing) previous.last = page;
    else problems.push({ first: page, last: page, missing });
  }
  const complete = !!draft && selected.length === draft.selected.length && selected.length > 0 && (pages === null
    ? selected.length === 1 && selected[0].page_start === null
    : Number.isInteger(pages) && coverage.every(({ count }) => count === 1));
  const blocked = busy || parentBusy || sending || rangeBusy;
  async function save() {
    if (blocked || !state?.can_review || !draft || (!pending.current && (stale || !complete || !draft.reason.trim() || !draft.acknowledged))) return;
    pending.current ??= { key: draft.pendingKey ?? crypto.randomUUID(), expected: draft.expected,
      body: { logical_document_ids: draft.selected, reason: draft.reason.trim(), visual_pages_reviewed: true } };
    const request = pending.current; setSending(true); setSubmitted(true); updateDraft({ ...draft, pendingKey: request.key }); setError(null); setSaved(null);
    try {
      const result = await partitionApi.review(refId, request.body, request.expected, request.key);
      if (!alive.current) return;
      pending.current = null; setSubmitted(false); setConflict(false); updateDraft(null); setSaved(result.revision_number); refresh(); onCreated();
    } catch (failure) {
      if (!alive.current) return;
      if (denied(failure)) { setState(null); setOriginal(null); updateDraft(null); onDenied(); }
      else if (failure instanceof ApiError && [409, 422, 428].includes(failure.status)) {
        pending.current = null; setSubmitted(false); updateDraft({ ...draft, pendingKey: undefined });
        if (failure.status === 409) { setConflict(true); refresh(); }
        setError(failure.status === 409 ? 'Die Aufteilung wurde inzwischen geändert. Ihre Eingaben bleiben erhalten.' : 'Die Aufteilung konnte nicht gespeichert werden. Bitte Seiten und Eingaben prüfen.');
      } else setError('Keine bestätigte Antwort erhalten. Senden Sie dieselbe Aufteilung erneut.');
    } finally { if (alive.current) setSending(false); }
  }
  const sourceDocument = selectedDocument ?? documents[0];
  const canInspect = !blocked && !!state?.can_export && !!original;
  return <section className="card min-w-0 grid gap-4" aria-label="Geprüfte Seitenaufteilung">
    <div className={headerRow}><h2>Seiten zu Belegen zusammenstellen</h2>
      <button className="btn" disabled={blocked} onClick={() => { setError(null); refresh(); }}>Aufteilung aktualisieren</button></div>
    <p>Ordnen Sie jede sichtbare Seite genau einem Beleg zu. Prüfen Sie die Grenzen anhand des Originals. Eingebettete XML-Daten und Anlagen werden hier nicht bewertet; Feldwerte und Kosten bleiben ungeprüft.</p>
    {needsDivision && <p>Ein Original mit mehreren Seiten wird erst an einen KI-Anbieter übermittelt, wenn Sie die Aufteilung gespeichert haben, und dann jeder Beleg nur mit seinen eigenen Seiten. Wählen Sie nur den Beleg mit allen Seiten, um das Original als einen Beleg zu bestätigen.</p>}
    <ListState flush loading={busy} error={error} retry={() => { setError(null); refresh(); }}
      empty={null} />
    {saved !== null && <Notice tone="success" confirmation onClose={() => setSaved(null)}>Aufteilung als Version {saved} gespeichert.</Notice>}
    {state && <>
      <div className="actions" hidden={inspecting && canInspect}>
        <button ref={inspectButton} className="btn" disabled={!canInspect} hidden={inspecting && canInspect} onClick={() => setInspecting(true)}>Originalseiten ansehen</button>
      </div>
      <div className="intake-review-grid" data-inspecting={inspecting && canInspect}>
      <section className="intake-source-pane grid gap-4" aria-label="Originalseiten">
        <h3 ref={sourceHeading} tabIndex={-1}>Originalseiten</h3>
        <p>{pages === null ? 'XML-Original' : `Original · ${pages} ${pages === 1 ? 'Seite' : 'Seiten'}`}</p>
        <p className="font-semibold">{sourceDocument && range(sourceDocument)}</p>
        {pages !== null && sourceDocument?.page_start != null && sourceDocument.page_end != null && <ol className="intake-page-numbers" aria-label="Seiten des Originals">
          {coverage.map(({ page }) => {
            const member = page >= sourceDocument.page_start! && page <= sourceDocument.page_end!;
            return <li key={page} className={member ? 'intake-page-member' : undefined}>Seite {page}{member && ` · Beleg ${documents.indexOf(sourceDocument) + 1}`}</li>;
          })}
        </ol>}
        {canInspect && original && <>
          <p>Die Seitenzahlen beziehen sich auf die Reihenfolge im Original. Öffnen Sie die Originaldatei zur Sichtprüfung.</p>
          <div className="actions">
            <a className="btn" href={intakeApi.content(original)} target="_blank" rel="noreferrer">Original zur Prüfung öffnen</a>
          </div>
        </>}
        {!state.can_export && <p>Für das Öffnen des Originals fehlt die Exportberechtigung.</p>}
        {inspecting && canInspect && <div className="actions">
          <button className="btn" onClick={() => { focusReturn.current = true; setInspecting(false); }}>Zurück zur Aufteilung</button>
        </div>}
      </section>
      <div className="intake-boundaries grid gap-4">
      <ListState flush loading={false} error={null} retry={refresh} empty={state.current ? null : "Keine geprüfte Aufteilung vorhanden."} />
      {state.current ? <div className="grid gap-2"><h3>Geprüfte Aufteilung · Version {state.current.revision_number}</h3>
        <p>{state.current.logical_document_ids.map(id => documents.find(item => item.id === id)).filter((item): item is LogicalDocument => !!item).map(range).join(' · ')}</p>
        <p><BreakableText>{state.current.reason}</BreakableText></p></div> : null}
      {!state.can_review && <p>Die Aufteilung ist derzeit nur lesbar.</p>}
      {state.can_review && draft && <>
        {stale && !submitted && <div className="grid gap-2"><p>Für eine neue Prüfung übernehmen Sie zuerst den aktuellen Stand. Dabei werden die Eingaben in diesem Formular zurückgesetzt.</p>
          <div className="actions">
            <button className="btn" disabled={blocked} onClick={() => { updateDraft(draftFrom(state)); setConflict(false); setError(null); setSaved(null); }}>Neueste Aufteilung übernehmen</button>
          </div></div>}
        <fieldset disabled={blocked || submitted} className="min-w-0 grid gap-4">
          <legend className="font-semibold">Belege für die Aufteilung auswählen</legend>
          <div className="choice-hang relative ps-2 max-h-64 overflow-auto grid gap-2">{documents.map((item, index) => <label key={item.id} className="choice-hang">
            <input type="checkbox" aria-label={`${range(item)} in Aufteilung aufnehmen`} checked={draft.selected.includes(item.id)} onChange={event => {
              updateDraft({ ...draft, pendingKey: undefined, selected: event.target.checked ? [...draft.selected, item.id] : draft.selected.filter(id => id !== item.id) }); setSaved(null);
            }} /><span>Beleg {index + 1} · {range(item)}</span></label>)}</div>
          <p>{complete ? 'Jede sichtbare Seite ist genau einmal enthalten.' : 'Die Auswahl muss alle sichtbaren Seiten ohne Lücken oder Überschneidungen enthalten.'}</p>
          {problems.length > 0 && <ul className="intake-coverage grid gap-2" aria-label="Seiten mit fehlender oder mehrfacher Zuordnung">
            {problems.map(({ first, last, missing }) => <li key={first}>{first === last ? `Seite ${first}` : `Seiten ${first}–${last}`}: {missing ? first === last ? 'fehlt' : 'fehlen' : 'mehrfach enthalten'}</li>)}
          </ul>}
          {complete && <div className="grid gap-2">
            {needsDivision && <p>Nach dem Speichern können die ausgewählten Belege ausgewertet werden.</p>}
            <ul className="grid gap-2">{documents.map((item, index) => <li key={item.id}>{draft.selected.includes(item.id)
              ? `Beleg ${index + 1} umfasst ${item.page_start === null ? 'das gesamte XML-Dokument' : item.page_start === item.page_end ? `die Seite ${item.page_start}` : `die Seiten ${item.page_start}–${item.page_end}`}.`
              : `Beleg ${index + 1} (${range(item)}) wird nicht ausgewertet.`}</li>)}</ul>
          </div>}
          <div className="select-caption-stack"><label className="block" htmlFor="partition-reason">Begründung der Aufteilung</label>
          <textarea id="partition-reason" className={inputClass} maxLength={1000} value={draft.reason} onChange={event => updateDraft({ ...draft, pendingKey: undefined, reason: event.target.value })} /></div>
          <label className="choice-hang"><input type="checkbox" checked={draft.acknowledged} onChange={event => updateDraft({ ...draft, acknowledged: event.target.checked })} />
            <span>Alle sichtbaren Seiten im Original geprüft und die Beleggrenzen bewusst gewählt.</span></label>
        </fieldset>
        <div className="actions"><button className="btn btn--primary" disabled={blocked || (!submitted && (stale || !complete || !draft.reason.trim() || !draft.acknowledged))} onClick={() => void save()}>
          {submitted ? 'Dieselbe Aufteilung erneut senden' : 'Aufteilung speichern'}</button>
        <button className="btn" disabled={blocked || submitted} onClick={() => { updateDraft(draftFrom(state)); setConflict(false); setError(null); setSaved(null); }}>Aufteilung abbrechen</button></div>
      </>}
      </div>
      </div>
    </>}
    {pages !== null && pages > 0 && <div hidden={!state?.can_review || !draft}>
      <RangeCreator refId={refId} documents={documents} pages={pages} disabled={blocked || submitted || stale || !state?.can_review || !draft}
        onDenied={onDenied} onCreated={onCreated} onBusy={setRangeBusy} />
    </div>}
    {pages !== null && pages > 0 && <VisualExtractPanel key={`extract-${refId}`} documents={documents}
      partitionId={state?.current?.id ?? null} memberIds={state?.current?.logical_document_ids ?? []}
      canRead={!!state?.can_export} canGenerate={!!state?.can_review && !!state?.can_export}
      parentGeneration={generation + parentGeneration} disabled={blocked || submitted} />}
  </section>;
}

function RangeCreator({ refId, documents, pages, disabled, onDenied, onCreated, onBusy }: {
  refId: string; documents: LogicalDocument[]; pages: number; disabled: boolean; onDenied: () => void; onCreated: () => void; onBusy: (busy: boolean) => void;
}) {
  const [start, setStart] = useState(''); const [end, setEnd] = useState(''); const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false); const [submitted, setSubmitted] = useState(false); const [error, setError] = useState<string | null>(null);
  const pending = useRef<{ key: string; body: { document_ref_id: string; page_start: number; page_end: number; reason: string } } | null>(null);
  const alive = useRef(true); useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const first = Number(start), last = Number(end);
  const exists = documents.some(item => item.page_start === first && item.page_end === last);
  const valid = Number.isInteger(first) && Number.isInteger(last) && first >= 1 && last >= first && last <= pages && !!reason.trim() && !exists && documents.length < 200;
  async function create() {
    if (disabled || busy || (!pending.current && !valid)) return;
    pending.current ??= { key: crypto.randomUUID(), body: { document_ref_id: refId, page_start: first, page_end: last, reason: reason.trim() } };
    setBusy(true); onBusy(true); setSubmitted(true); setError(null);
    try {
      await partitionApi.createRange(pending.current.body, pending.current.key);
      if (!alive.current) return;
      pending.current = null; setSubmitted(false); setStart(''); setEnd(''); setReason(''); onCreated();
    } catch (failure) {
      if (!alive.current) return;
      if (denied(failure)) onDenied();
      else if (failure instanceof ApiError && [409, 422].includes(failure.status)) {
        pending.current = null; setSubmitted(false); setError('Seitenbereich nicht angelegt. Bitte vorhandene Belege und Seitenangaben prüfen.'); onCreated();
      } else setError('Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Seitenbereich.');
    } finally { if (alive.current) { setBusy(false); onBusy(false); } }
  }
  return <details><summary className="cursor-pointer">Weiteren Seitenbereich anlegen</summary><div className="grid min-w-0 gap-4">
    <p>Seiten beziehen sich auf ihre Reihenfolge im Original. Ein neuer Bereich bleibt ein ungeprüfter Vorschlag; ausgewertet wird er erst, wenn Sie eine Aufteilung mit ihm gespeichert haben.</p>
    <fieldset disabled={disabled || busy || submitted} className="grid gap-4">
      <div className="grid min-w-0 grid-cols-2 gap-4"><label className="select-caption-stack">Erste Seite<input className={inputClass} type="number" min={1} max={pages} value={start} onChange={event => setStart(event.target.value)} /></label>
        <label className="select-caption-stack">Letzte Seite<input className={inputClass} type="number" min={1} max={pages} value={end} onChange={event => setEnd(event.target.value)} /></label></div>
      <label className="select-caption-stack">Grund für den Seitenbereich<input className={inputClass} maxLength={1000} value={reason} onChange={event => setReason(event.target.value)} /></label>
    </fieldset>
    {exists && !submitted && <p>Dieser Seitenbereich ist bereits in der Auswahl vorhanden.</p>}
    {documents.length >= 200 && <p>Die Höchstzahl von 200 Belegvorschlägen ist erreicht.</p>}
    <div className="actions">
      <button className="btn" disabled={disabled || busy || (!submitted && !valid)} onClick={() => void create()}>{submitted ? 'Denselben Seitenbereich erneut senden' : 'Seitenbereich anlegen'}</button>
    </div>
    {error && <p role="alert" className="error-text">{error}</p>}
  </div></details>;
}
