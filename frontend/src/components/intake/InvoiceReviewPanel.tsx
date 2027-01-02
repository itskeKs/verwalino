import { headerRow } from "../../lib/utils";
import { ListState } from "../ui/list-state";
import { DateField } from "../ui/date-field";
import { Select } from "../ui/select";
import { centsFromDecimal, formatDate, formatDateTime, formatDecimal, formatMoney } from "../../lib/format";
import { useEffect, useRef, useState } from 'react';
import { ContextDecisionPanel } from './ContextDecisionPanel';
import { DuplicateComparisonPanel } from './DuplicateComparisonPanel';
import { ApiError } from '../../api/client';
import type { AssignmentProposal, ExtractionRevision } from '../../api/intake';
import { invoiceReviewsApi, type InvoiceReviewCommand, type InvoiceReviewHistory } from '../../api/invoiceReviews';
import { amountInputValue, amountReader, type AmountReader } from '../../lib/germanAmount';
import { BreakableText } from "../ui/BreakableText";

type Form = { seller_name: string; document_number: string; document_kind: '' | 'invoice' | 'credit_note'; currency: '' | 'EUR';
  invoice_date: string; service_period_from: string; service_period_to: string; gross_amount: string; vat_amount: string; vat_rate: string };
type Draft = { expected: string | null; proposal: string; extraction: string; form: Form; reason: string; acknowledged: boolean; origin: string };
const fields: { key: keyof Omit<Form, 'document_kind' | 'currency'>; label: string; date?: boolean; max?: number }[] = [
  { key: 'seller_name', label: 'Aussteller geprüft', max: 255 }, { key: 'document_number', label: 'Belegnummer geprüft', max: 100 },
  { key: 'invoice_date', label: 'Rechnungsdatum geprüft', date: true }, { key: 'service_period_from', label: 'Leistungszeitraum von', date: true },
  { key: 'service_period_to', label: 'Leistungszeitraum bis', date: true }, { key: 'gross_amount', label: 'Bruttobetrag geprüft' },
  { key: 'vat_amount', label: 'Umsatzsteuerbetrag (optional)' }, { key: 'vat_rate', label: 'Umsatzsteuersatz (optional)' },
];
const inputClass = 'w-full rounded-md border border-input bg-background px-3 py-2 disabled:opacity-60';
function fresh(history: InvoiceReviewHistory, proposal: AssignmentProposal, extraction: ExtractionRevision): Draft {
  const prior = history.items[0]; const reuse = prior?.assignment_proposal_id === proposal.id;
  const value = (key: string) => typeof extraction.payload?.[key] === 'string' ? extraction.payload[key] as string : '';
  return { expected: prior?.id ?? null, proposal: proposal.id, extraction: extraction.id, reason: '', acknowledged: false,
    origin: reuse ? 'Startwerte aus dem letzten menschlichen Prüfstand.' : 'Startwerte aus ungeprüfter Extraktion. Fehlende Werte bitte am Original prüfen.',
    form: reuse ? { seller_name: prior.seller_name, document_number: prior.document_number, document_kind: prior.document_kind, currency: prior.currency,
      invoice_date: prior.invoice_date, service_period_from: prior.service_period_from, service_period_to: prior.service_period_to,
      gross_amount: amountInputValue(prior.gross_amount), vat_amount: amountInputValue(prior.vat_amount), vat_rate: amountInputValue(prior.vat_rate) }
      : { seller_name: value('vendor_name'), document_number: value('document_number'), document_kind: '', currency: '', invoice_date: value('invoice_date'),
        service_period_from: value('service_period_from'), service_period_to: value('service_period_to'), gross_amount: amountInputValue(value('gross_amount')), vat_amount: amountInputValue(value('vat_amount')), vat_rate: value('vat_rate') } };
}
function reviewed(draft: Draft, amounts: AmountReader): InvoiceReviewCommand | null {
  // The two amounts go through the one parser; the rate is a percentage and keeps its own check.
  const f = draft.form; const amount = amounts.optional('Bruttobetrag geprüft', f.gross_amount, ''); const vat = amounts.optional('Umsatzsteuerbetrag', f.vat_amount, null); const rate = f.vat_rate.trim().replace(',', '.') || null;
  if (!f.seller_name.trim() || !f.document_number.trim() || !f.document_kind || f.currency !== 'EUR' || !draft.acknowledged || !draft.reason.trim()
    || ![f.invoice_date, f.service_period_from, f.service_period_to].every(value => /^\d{4}-\d{2}-\d{2}$/.test(value)) || f.service_period_from > f.service_period_to
    || amounts.refusal || !amount || amount === '0.00' || (f.document_kind === 'credit_note') !== amount.startsWith('-')
    || (rate !== null && !/^(?:(?:0|[1-9][0-9]?)(?:\.[0-9]{1,2})?|100(?:\.0{1,2})?)$/.test(rate))) return null;
  return { ...f, seller_name: f.seller_name.trim(), document_number: f.document_number.trim(), document_kind: f.document_kind, currency: f.currency,
    gross_amount: amount, vat_amount: vat, vat_rate: rate, assignment_proposal_id: draft.proposal, fields_reviewed: true, reason: draft.reason.trim() };
}

export function InvoiceReviewPanel({ logicalId, proposal, extraction, ready, parentBusy, parentGeneration, onDenied }: {
  logicalId: string; proposal: AssignmentProposal | null; extraction: ExtractionRevision | null; ready: boolean; parentBusy: boolean; parentGeneration: number; onDenied: () => void;
}) {
  const [history, setHistory] = useState<InvoiceReviewHistory | null>(null); const [draft, setDraft] = useState<Draft | null>(null);
  const [generation, setGeneration] = useState(0); const [busy, setBusy] = useState(true); const [sending, setSending] = useState(false);
  const [submitted, setSubmitted] = useState(false); const [conflict, setConflict] = useState(false); const [error, setError] = useState<string | null>(null);
  const pending = useRef<{ expected: string | null; key: string; body: InvoiceReviewCommand } | null>(null);
  const alive = useRef(true); useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true);
    invoiceReviewsApi.history(logicalId, controller.signal).then(value => { if (!controller.signal.aborted) {
      setHistory(value); if (proposal && extraction && ready) setDraft(previous => previous ?? fresh(value, proposal, extraction));
    } }).catch(failure => { if (!controller.signal.aborted) {
      setHistory(null); setError('Feldprüfungen derzeit nicht verfügbar. Bitte erneut laden.');
      if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) { pending.current = null; setSubmitted(false); setDraft(null); onDenied(); }
    } }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [logicalId, proposal, extraction, ready, generation, parentGeneration, onDenied]);
  const blocked = busy || parentBusy || sending;
  const stale = conflict || !!draft && (draft.proposal !== proposal?.id || draft.extraction !== extraction?.id || draft.expected !== (history?.items[0]?.id ?? null));
  const canReview = !!proposal && history?.reviewable_assignment_id === proposal.id;
  function edit(key: keyof Form, value: string) { if (draft) setDraft({ ...draft, acknowledged: false, form: { ...draft.form, [key]: value } }); }
  async function save() {
    if (blocked || !history || !canReview || !draft || (!pending.current && (stale || !ready))) return;
    if (!pending.current) {
      const amounts = amountReader(); const body = reviewed(draft, amounts);
      if (amounts.refusal || !body) { setError(amounts.refusal?.message ?? 'Bitte Belegart, Währung, Pflichtfelder und Zeitraum prüfen. Rechnungen benötigen positive, Gutschriften negative Beträge mit höchstens zwei Nachkommastellen.'); return; }
      pending.current = { expected: draft.expected, key: crypto.randomUUID(), body };
    }
    const request = pending.current; setSending(true); setSubmitted(true); setError(null);
    try {
      await invoiceReviewsApi.create(logicalId, request.body, request.expected, request.key);
      if (!alive.current) return;
      pending.current = null; setSubmitted(false); setDraft(null); setConflict(false); setGeneration(value => value + 1);
    } catch (failure) {
      if (!alive.current) return;
      if (failure instanceof ApiError && [401, 403, 404, 409, 422, 428].includes(failure.status)) {
        pending.current = null; setSubmitted(false);
        if ([401, 403, 404].includes(failure.status)) { setHistory(null); setDraft(null); }
        if (failure.status === 409) setConflict(true);
        setError(failure.status === 409 ? 'Der Prüfstand oder seine Grundlage wurde geändert. Ihre Eingaben bleiben erhalten.' : 'Feldprüfung nicht gespeichert. Bitte Werte und Berechtigung prüfen.');
        setGeneration(value => value + 1);
      } else setError('Keine bestätigte Antwort erhalten. Senden Sie dieselbe Feldprüfung erneut.');
    } finally { if (alive.current) setSending(false); }
  }
  return <><section className="card min-w-0 grid gap-4" aria-label="Rechnungsfelder prüfen">
    <div className={headerRow}><h2>Rechnungsfelder prüfen</h2><button className="btn" disabled={blocked} onClick={() => { setError(null); setGeneration(value => value + 1); }}>Feldprüfungen aktualisieren</button></div>
    <p>Hier halten Sie Ihre Prüfung der Feldwerte fest. Zuordnungskonflikte, Steuerbehandlung und Dubletten bleiben separat zu klären; es werden keine Kosten bestätigt.</p>
    <ListState flush loading={busy} error={error} retry={() => { setError(null); setGeneration(value => value + 1); }}
      empty={history?.items.length === 0 ? "Keine lesbare Feldprüfung vorhanden." : null} />
    {history && <>
      {history.items.map((review, index) => <details key={review.id} open={index === 0} className="min-w-0">
        <summary className="cursor-pointer">Menschlicher Prüfstand · Version {review.revision_number} · {formatDateTime(review.created_at)}</summary><div className="grid min-w-0 gap-4">
        <p><BreakableText>{review.seller_name}</BreakableText> · <BreakableText>{review.document_number}</BreakableText> · {review.document_kind === 'credit_note' ? 'Gutschrift' : 'Rechnung'}</p>
        <p>Brutto: {formatMoney(centsFromDecimal(review.gross_amount))} · Umsatzsteuer: {review.vat_amount != null ? formatMoney(centsFromDecimal(review.vat_amount)) : 'unbekannt'} · Satz: {review.vat_rate === null ? 'unbekannt' : formatDecimal(review.vat_rate) + ' %'}</p>
        <p>Rechnungsdatum: {formatDate(review.invoice_date)} · Leistungszeitraum: {formatDate(review.service_period_from)} bis {formatDate(review.service_period_to)}</p>
        <p><BreakableText>{review.reason}</BreakableText></p>
        {review.assignment_state === 'blocked' && <p>Der zugrunde liegende Zuordnungsvorschlag bleibt gesperrt.</p>}
        {review.assignment_proposal_id !== proposal?.id && <p>Prüfstand einer früheren Zuordnung; nicht automatisch übernommen.</p>}
      </div></details>)}
      {history.next_before_revision && <p>Hier werden die letzten 20 lesbaren Feldprüfungen angezeigt.</p>}
      {!ready && <p>Eine aktuelle Zuordnung auf geprüfter Aufteilung und verfügbarem Extraktionsstand wird benötigt.</p>}
      {!canReview && <p>Die Feldprüfung ist derzeit nur lesbar.</p>}
      {canReview && draft && <>
        {stale && !submitted && <div className="grid gap-2"><p>Prüfen Sie die geänderte Grundlage. Beim Übernehmen werden die Eingaben durch deren Startwerte ersetzt.</p>
          <div className="actions">
            <button className="btn" disabled={blocked || !ready || !proposal || !extraction} onClick={() => { if (proposal && extraction) { setDraft(fresh(history, proposal, extraction)); setConflict(false); setError(null); } }}>Neue Feldgrundlage übernehmen</button>
          </div></div>}
        <p>{draft.origin}</p><p>Beträge wie 1.234,56 oder 1234,56 eingeben. Bei Gutschriften das Minuszeichen ausdrücklich übernehmen. Leere Umsatzsteuerfelder bedeuten unbekannt.</p>
        <fieldset disabled={blocked || submitted || !ready} className="min-w-0 grid gap-4">
          <div className="select-caption-grid grid min-w-0 gap-4 md:grid-cols-2">
            <div className="select-caption-stack"><label htmlFor="review-kind">Belegart geprüft</label><Select id="review-kind" className="w-full select-padded" value={draft.form.document_kind} onChange={event => edit('document_kind', event.target.value)}><option value="">Bitte wählen</option><option value="invoice">Rechnung</option><option value="credit_note">Gutschrift</option></Select></div>
            <div className="select-caption-stack"><label htmlFor="review-currency">Währung geprüft</label><Select id="review-currency" className="w-full select-padded" value={draft.form.currency} onChange={event => edit('currency', event.target.value)}><option value="">Bitte wählen</option><option value="EUR">EUR</option></Select></div>
            {fields.map(field => <div key={field.key} className="min-w-0"><label htmlFor={`review-${field.key}`}>{field.label}</label>
              {field.date ? <DateField id={`review-${field.key}`} className={`block ${inputClass}`} value={draft.form[field.key]} onChange={event => edit(field.key, event.target.value)} />
                : <input id={`review-${field.key}`} className={inputClass} type="text" maxLength={field.max ?? 32} value={draft.form[field.key]} onChange={event => edit(field.key, event.target.value)} />}</div>)}
          </div>
          <div className="select-caption-stack"><label className="block" htmlFor="review-reason">Begründung der Feldprüfung</label><textarea id="review-reason" className={inputClass} maxLength={1000} value={draft.reason} onChange={event => setDraft({ ...draft, reason: event.target.value })} /></div>
          <label className="choice-hang"><input type="checkbox" checked={draft.acknowledged} onChange={event => setDraft({ ...draft, acknowledged: event.target.checked })} /><span>Die angegebenen Rechnungsfelder am Original geprüft; fehlende Werte bewusst ergänzt.</span></label>
        </fieldset>
        <div className="actions">
          <button className="btn" disabled={blocked || (!submitted && (stale || !ready || !draft.acknowledged || !draft.reason.trim()))} onClick={() => void save()}>{submitted ? 'Dieselbe Feldprüfung erneut senden' : 'Feldprüfung speichern'}</button>
        </div>
      </>}
    </>}
  </section><DuplicateComparisonPanel reviewId={history?.items[0]?.id ?? null} ready={ready && history?.items[0]?.assignment_proposal_id === proposal?.id}
    parentBusy={blocked} parentGeneration={parentGeneration + generation} /><ContextDecisionPanel logicalId={logicalId} proposalId={proposal?.id ?? null} reviewId={history?.items[0]?.id ?? null}
    ready={ready && history?.items[0]?.assignment_proposal_id === proposal?.id} parentBusy={blocked} parentGeneration={parentGeneration + generation}
    onDenied={onDenied} /></>;
}
