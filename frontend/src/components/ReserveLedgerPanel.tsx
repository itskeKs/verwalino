import { Select } from "./ui/select";
import { ReserveEvidenceFields } from './ReserveEvidenceFields';
import { reserveCostOptions, reserveResolutionOptions } from '../lib/reserveEvidence';
import { useEffect, useId, useState, type FocusEvent } from 'react';
import { addReserveOverride, deleteReserveContribution, reduceReserveContribution, getReserveLedger, listCostEntries, listPayments, listRegisterEntries } from '../api/endpoints';
import type { CostEntry, Payment, RegisterEntry, ReserveComponent, ReserveLedger, ReserveOverride } from '../api/types';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from './ui/dialog';
import { centsFromDecimal, formatDate, formatMoney } from '../lib/format';
import { amountInputValue, amountReader, parseGermanAmount } from '../lib/germanAmount';

// Leave space for the outline when a focused field is partly outside the scrolling fieldset.
function revealFocusedField(event: FocusEvent<HTMLFieldSetElement>) {
  event.target.scrollIntoView?.({ block: 'nearest' });
}

const reasonPrivacyHint = 'Bitte keine personenbezogenen Daten eintragen.';
const labels: Record<string, string> = { PLANNED: 'Geplant (Soll)', CONTRIBUTION: 'Gebuchte Zuführung', WITHDRAWAL: 'Finanzierte Entnahme',
  OVERRIDE: 'Begründete Korrektur', OPENING: 'Anfangsbestand', ADJUSTMENT: 'Sonstige Korrektur', FUNDING: 'Finanzierte Entnahme verknüpfen',
  LATE_CASH: 'Nachträgliche Buchungen zum abgeschlossenen Jahr', UNASSIGNED: 'Ohne Planbezug' };
const componentLabels: Record<string, string> = { ...labels, CONTRIBUTION: 'Zuführungskorrektur', PAYMENT_ASSIGNMENT: 'Gebuchte Zuführung', WITHDRAWAL: 'Entnahmekorrektur', OPENING: 'Korrektur Anfangsbestand' };
// Rows of the payment record that carry their own sentence as the label (a pinned entry, a counter-entry, a kept late row).
const recordRowCorrections = new Set(['PINNED', 'COUNTER', 'KEPT']);
const reversalLabels: Record<string, string> = { WITHDRAWAL: 'Rücknahme einer Entnahmekorrektur', ADJUSTMENT: 'Rücknahme einer sonstigen Korrektur' };
const cents = (amount: string) => {
  const [whole, fraction = ''] = amount.replace('-', '').split('.');
  return (BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'))) * (amount.startsWith('-') ? -1n : 1n);
};
const decimalAmount = (value: bigint) => {
  const absolute = value < 0n ? -value : value;
  return `${value < 0n ? '-' : ''}${absolute / 100n}.${String(absolute % 100n).padStart(2, '0')}`;
};

export function ReserveLedgerPanel({ runId, propertyId, status, onChanged, onOpeningLoaded, disabled = false, refreshKey = 0, readOnly = false, formatError }: {
  runId: string; propertyId: string; status: string; onChanged: () => void; disabled?: boolean; refreshKey?: number; readOnly?: boolean;
  onOpeningLoaded?: (opening: string | null) => void;
  formatError?: (error: unknown, fallback: string) => string;
}) {
  const [ledger, setLedger] = useState<ReserveLedger | null>(null);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  const [open, setOpen] = useState(false);
  const [component, setComponent] = useState<ReserveComponent | 'PAYMENT_ASSIGNMENT'>('ADJUSTMENT');
  const [amount, setAmount] = useState('');
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState('');
  const [reduction, setReduction] = useState<ReserveLedger['entries'][number] | null>(null);
  const [reducedTo, setReducedTo] = useState('');
  const [reductionReason, setReductionReason] = useState('');
  const [reductionError, setReductionError] = useState('');
  const [takeBack, setTakeBack] = useState<ReserveLedger['entries'][number] | null>(null);
  const [takeBackReason, setTakeBackReason] = useState('');
  const [takeBackError, setTakeBackError] = useState('');
  const [sources, setSources] = useState<{ payments: Payment[]; costs: CostEntry[]; register: RegisterEntry[] } | null>(null);
  const [payment, setPayment] = useState('');
  const [unit, setUnit] = useState('');
  const [cost, setCost] = useState('');
  const [register, setRegister] = useState('');
  const lockReasonId = useId();
  const reasonHintId = useId();
  const reductionReasonHintId = useId();
  const takeBackReasonHintId = useId();
  const typedAmount = parseGermanAmount(amount);
  const openingDifference = ledger && typedAmount !== null ? decimalAmount(cents(typedAmount) - cents(ledger.opening_balance)) : null;
  const locked = status !== 'draft' || ledger?.frozen;

  useEffect(() => {
    let active = true;
    setLedger(null); setError(''); onOpeningLoaded?.(null);
    getReserveLedger(runId).then(value => { if (active) { setLedger(value); onOpeningLoaded?.(value.opening_balance); } })
      .catch(err => { if (active) setError(formatError ? formatError(err, 'Rücklagenbuch konnte nicht geladen werden.') : err instanceof Error ? err.message : 'Rücklagenbuch konnte nicht geladen werden.'); });
    return () => { active = false; };
  }, [runId, status, version, refreshKey, onOpeningLoaded, formatError]);

  useEffect(() => {
    if (!open || component !== 'FUNDING') return;
    let active = true;
    setSources(null); setFormError('');
    Promise.all([listPayments({ status: 'booked' }), listCostEntries({ property_id: propertyId, status: 'confirmed' }), listRegisterEntries(propertyId)])
      .then(([payments, costs, register]) => { if (active) setSources({ payments: payments.filter(p => p.property_id === propertyId && p.payment_type === 'RUECKLAGENENTNAHME' && p.direction === 'OUT' && !p.reverses_id), costs, register }); })
      .catch(() => { if (active) setFormError('Finanzierungsbelege konnten nicht geladen werden. Bitte versuchen Sie es erneut.'); });
    return () => { active = false; };
  }, [open, component, propertyId]);

  async function save(event: React.FormEvent) {
    event.preventDefault(); setFormError('');
    const amounts = amountReader();
    const normalized = component === 'FUNDING' ? '0.00' : amounts.required(component === 'OPENING' ? 'Korrigierter Anfangsbestand (gesamt)' : 'Betrag', amount);
    if (amounts.refusal) { setFormError(amounts.refusal.message); return; }
    if (!reason.trim()) { setFormError('Bitte begründen Sie die Rücklagenkorrektur.'); return; }
    if (component === 'CONTRIBUTION' && !unit) {
      setFormError('Bitte wählen Sie für die Zuführungskorrektur eine Einheit.'); return;
    }
    if ((component === 'FUNDING' || component === 'PAYMENT_ASSIGNMENT') && !payment) {
      setFormError('Bitte wählen Sie eine gebuchte Zahlung.'); return;
    }
    if ((component === 'FUNDING' || component === 'WITHDRAWAL' || component === 'ADJUSTMENT') && (!cost || !register)) {
      setFormError('Bitte verknüpfen Sie einen bestätigten Kostenbeleg und einen Beschluss aus der Beschluss-Sammlung.'); return;
    }
    const body: ReserveOverride = component === 'OPENING'
      ? { component, corrected_opening_balance: normalized, reason: reason.trim(), expected_opening_balance: ledger!.opening_balance }
      : { component: component === 'PAYMENT_ASSIGNMENT' ? 'CONTRIBUTION' : component, amount: normalized, reason: reason.trim() };
    if (component === 'WITHDRAWAL' || component === 'ADJUSTMENT') Object.assign(body, { cost_entry_id: cost, register_entry_id: register });
    if (component === 'FUNDING') Object.assign(body, { payment_id: payment, cost_entry_id: cost, register_entry_id: register });
    else if (component === 'PAYMENT_ASSIGNMENT') body.payment_id = payment;
    else if (component === 'CONTRIBUTION') body.unit_id = unit;
    setSaving(true);
    try {
      await addReserveOverride(runId, body);
      if (component === 'PAYMENT_ASSIGNMENT') setComponent('CONTRIBUTION');
      setOpen(false); setAmount(''); setReason(''); setPayment(''); setUnit(''); setVersion(v => v + 1); onChanged();
    } catch (err) { setFormError(formatError ? formatError(err, 'Korrektur konnte nicht gespeichert werden. Bitte erneut versuchen.') : err instanceof Error ? err.message : 'Korrektur konnte nicht gespeichert werden.'); }
    finally { setSaving(false); }
  }

  async function reduce(remove: boolean) {
    setReductionError('');
    if (!reductionReason.trim()) {
      setReductionError('Bitte begründen Sie die Rücklagenkorrektur.'); return;
    }
    const amounts = amountReader();
    const target = amounts.required('Verbleibender Korrekturbetrag', reducedTo);
    if (!remove && amounts.refusal) { setReductionError(amounts.refusal.message); return; }
    if (!reduction?.id || locked) return;
    setSaving(true);
    try {
      if (remove) await deleteReserveContribution(runId, reduction.id, reductionReason.trim());
      else await reduceReserveContribution(runId, reduction.id, target, reductionReason.trim());
      setReduction(null); setVersion(v => v + 1); onChanged();
    } catch (err) { setReductionError(formatError ? formatError(err, 'Korrektur konnte nicht geändert werden. Bitte erneut versuchen.') : err instanceof Error ? err.message : 'Korrektur konnte nicht geändert werden.'); }
    finally { setSaving(false); }
  }

  async function takeBackCorrection() {
    setTakeBackError('');
    if (!takeBackReason.trim()) {
      setTakeBackError('Bitte begründen Sie die Rücklagenkorrektur.'); return;
    }
    if (!takeBack?.id || locked) return;
    setSaving(true);
    try {
      await deleteReserveContribution(runId, takeBack.id, takeBackReason.trim());
      setTakeBack(null); setVersion(v => v + 1); onChanged();
    } catch (err) { setTakeBackError(formatError ? formatError(err, 'Korrektur konnte nicht zurückgenommen werden. Bitte erneut versuchen.') : err instanceof Error ? err.message : 'Korrektur konnte nicht zurückgenommen werden.'); }
    finally { setSaving(false); }
  }

  const takenBack = new Set(ledger?.entries.filter(entry => entry.reverses_entry_id && entry.component !== 'CONTRIBUTION').map(entry => entry.reverses_entry_id));

  return <section className="card" style={{ marginBottom: '1rem' }} aria-label="Rücklagenbuch">
    <h2>Erhaltungsrücklage · Rücklagenbuch</h2>
    <p>Ist-Bewegungen nach Wertstellung. Geplante Zuführungen erhöhen den verfügbaren Bestand erst mit der Zahlung.</p>
    {error && <p role="alert">{error} <button className="btn" onClick={() => setVersion(v => v + 1)}>Erneut laden</button></p>}
    {!ledger && !error && <p>Rücklagenbuch wird geladen…</p>}
    {ledger && <>
      {status === 'finalized' && <p>Finalisierter Rücklagenstand · unveränderbarer Snapshot{ledger.booking_basis === 'LEGACY_SNAPSHOT' ? ' (historische manuelle Erfassung)' : ''}.</p>}
      {ledger.overdrawn && <p role="alert" className="error-text">Die Rücklage ist überzogen. Bitte prüfen Sie die Finanzierung und die Belege.</p>}
      {ledger.entries.some(entry => entry.kind === 'UNASSIGNED') && <p role="alert">Zahlungen ohne Planbezug sind noch nicht der Rücklage zugeordnet. Bitte ergänzen Sie einen finalisierten Wirtschaftsplan oder erfassen Sie eine begründete Zuordnung vor der Berechnung.</p>}
      {!!ledger.unlinked_payment_ids?.some(id => !ledger.entries.some(entry => entry.payment_id === id && entry.kind === 'UNASSIGNED')) && <p role="alert">Für Rücklagenentnahmen fehlen Kostenbeleg und Beschluss. Bitte verknüpfen Sie diese vor der Berechnung.</p>}
      <dl className="form-grid">
        {([['Anfangsbestand', ledger.opening_balance],
          ...(ledger.opening_corrections && ledger.opening_corrections !== '0.00' ? [['Anpassung aus Korrekturen früherer Abrechnungen', ledger.opening_corrections]] : []),
          ['Geplante Zuführung (Soll)', ledger.planned_contributions_total],
          ['Tatsächliche Zuführung (Ist)', ledger.contributions_total], ['Entnahmen', ledger.withdrawals_total],
          ['Sonstige Korrekturen', ledger.overrides_total],
          ...(ledger.late_cash_total && ledger.late_cash_total !== '0.00' ? [[labels.LATE_CASH, ledger.late_cash_total]] : []),
          ['Endbestand', ledger.closing_balance]] as const).map(([label, value]) =>
          <div key={label}><dt>{label}</dt><dd style={{ margin: 0, fontFamily: 'var(--mono)' }}>{value === null ? 'Historisch nicht erfasst' : formatMoney(centsFromDecimal(value))}</dd></div>)}
      </dl>
      <div>
        <table className="data-table reserve-ledger-table"><thead><tr><th>Datum</th><th>Art / Beleg</th><th>Betrag</th></tr></thead>
          <tbody>{ledger.entries.map((entry, index) => {
            const recordRow = !!entry.reason && recordRowCorrections.has(entry.correction ?? '');
            return <tr key={`${entry.id ?? entry.kind}-${entry.date}-${index}`}>
            <td data-label="Datum" style={{ whiteSpace: 'nowrap' }}>{formatDate(entry.date)}</td>
            <td data-label="Art / Beleg" style={{ overflowWrap: 'break-word' }}>{recordRow ? entry.reason : <>{labels[entry.kind] ?? entry.kind}{entry.component && ` · ${(entry.kind === 'OVERRIDE' ? componentLabels : labels)[entry.component] ?? entry.component}`}</>}
              {entry.reverses_entry_id && <div>{(entry.component && reversalLabels[entry.component]) || (cents(entry.amount) > 0n ? 'Wiederherstellung einer Zuführungskorrektur' : 'Verringerung einer Zuführungskorrektur')}</div>}
              {entry.id && takenBack.has(entry.id) && <div>Zurückgenommen</div>}
              {entry.current_amount !== undefined && <div>Verbleibende Korrektur: {formatMoney(centsFromDecimal(entry.current_amount))}</div>}
              {entry.reason && !recordRow && <div style={{ overflowWrap: 'break-word' }}>{entry.reason}</div>}
              {entry.owner_name && <div>Eigentümer: {entry.owner_name}</div>}
              {entry.payment_id && <div><a className="link" href={`/zahlungen/${entry.payment_id}`}>Zahlung: {entry.payment_note || `${formatDate(entry.date)} · ${formatMoney(centsFromDecimal(entry.amount))}`}</a></div>}
              {entry.unit_id && <div>Einheit: {entry.unit_number ?? 'Nicht verfügbar'}</div>}
              {entry.cost_entry_id && <div><a className="link" href={`/kosten/${entry.cost_entry_id}`}>Kostenbeleg: {entry.cost_document_number || 'Beleg öffnen'}</a></div>}
              {!readOnly && !locked && entry.id && entry.can_take_back && <div className="actions">{entry.current_amount !== undefined
                ? <button className="btn" disabled={disabled} onClick={() => {
                  setReduction(entry); setReducedTo(amountInputValue(entry.current_amount)); setReductionReason(''); setReductionError('');
                }}>Korrektur ändern / löschen</button>
                : <button className="btn" disabled={disabled} onClick={() => {
                  setTakeBack(entry); setTakeBackReason(''); setTakeBackError('');
                }}>Korrektur zurücknehmen</button>}</div>}
              {entry.register_entry_id && <div><a className="link" href={`/beschluss-sammlung?property_id=${propertyId}#beschluss-${entry.register_entry_id}`}>Beschluss{entry.register_sequence_number ? ` Nr. ${entry.register_sequence_number}` : ' öffnen'}</a></div>}
            </td><td data-label="Betrag" style={{ whiteSpace: 'nowrap', fontFamily: 'var(--mono)' }}>{formatMoney(centsFromDecimal(entry.amount))}</td>
          </tr>; })}</tbody></table>
      </div>
      {ledger.entries.length === 0 && <p>Keine Einzelbewegungen in diesem Rücklagenstand.</p>}
      {!readOnly && <button className="btn" disabled={disabled || locked} aria-describedby={locked ? lockReasonId : undefined} onClick={() => {
        if (component === 'OPENING') setAmount(amountInputValue(ledger.opening_balance));
        setOpen(true);
      }}>Korrektur erfassen</button>}
      {locked && <p id={lockReasonId}>Die Rücklage dieses Zeitraums ist finalisiert.</p>}
    </>}
    <Dialog open={reduction !== null} onOpenChange={value => { if (!saving && !value) setReduction(null); }}>
      <DialogContent className="reserve-correction-dialog">
        <DialogTitle>Korrektur ändern / löschen</DialogTitle>
        <DialogDescription>Jede Änderung wird mit Ihrer Begründung als neue Gegenbuchung festgehalten. Sie können die Korrektur bis zum ursprünglichen Betrag und nur im Rahmen des gebuchten Hausgelds wiederherstellen. Beim Löschen wird der verbleibende Korrekturbetrag vollständig aufgehoben.</DialogDescription>
        <form noValidate onSubmit={event => { event.preventDefault(); void reduce(false); }}>
          <fieldset disabled={saving || disabled} onFocus={revealFocusedField} className="form-grid" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
            <p>Einheit: {reduction?.unit_number}. Verbleibende Korrektur: {formatMoney(centsFromDecimal(reduction?.current_amount ?? '0.00'))}.</p>
            <label>Verbleibender Korrekturbetrag *<input required inputMode="decimal" value={reducedTo} onChange={event => setReducedTo(event.target.value)} /></label>
            <div>
              <label>Begründung *<textarea required maxLength={2000} aria-describedby={reductionReasonHintId} value={reductionReason} onChange={event => setReductionReason(event.target.value)} /></label>
              <p id={reductionReasonHintId} className="mt-4 text-sm text-muted-foreground">{reasonPrivacyHint}</p>
            </div>
            {reductionError && <p role="alert" className="error-text">{reductionError}</p>}
          </fieldset>
          <div className="form-actions">
            <button className="btn btn--primary" disabled={saving || disabled} type="submit">Korrektur speichern</button>
            <button className="btn btn--danger" disabled={saving || disabled} type="button" onClick={() => void reduce(true)}>Korrektur löschen</button>
            <button className="btn" disabled={saving} type="button" onClick={() => setReduction(null)}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={takeBack !== null} onOpenChange={value => { if (!saving && !value) setTakeBack(null); }}>
      <DialogContent className="reserve-correction-dialog">
        <DialogTitle>Korrektur zurücknehmen</DialogTitle>
        <DialogDescription>Die Korrektur bleibt im Rücklagenbuch sichtbar. Eine Gegenbuchung in gleicher Höhe mit Ihrer Begründung hebt sie auf.</DialogDescription>
        <form noValidate onSubmit={event => { event.preventDefault(); void takeBackCorrection(); }}>
          <fieldset disabled={saving || disabled} onFocus={revealFocusedField} className="form-grid" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
            <p>{takeBack?.component ? componentLabels[takeBack.component] ?? takeBack.component : ''} · {formatMoney(centsFromDecimal(takeBack?.amount ?? '0.00'))}
              {takeBack?.cost_entry_id && <> · Kostenbeleg: {takeBack.cost_document_number || 'Beleg'}</>}</p>
            <div>
              <label>Begründung *<textarea required maxLength={2000} aria-describedby={takeBackReasonHintId} value={takeBackReason} onChange={event => setTakeBackReason(event.target.value)} /></label>
              <p id={takeBackReasonHintId} className="mt-4 text-sm text-muted-foreground">{reasonPrivacyHint}</p>
            </div>
            {takeBackError && <p role="alert" className="error-text">{takeBackError}</p>}
          </fieldset>
          <div className="form-actions">
            <button className="btn btn--primary" disabled={saving || disabled} type="submit">Zurücknehmen</button>
            <button className="btn" disabled={saving} type="button" onClick={() => setTakeBack(null)}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={open} onOpenChange={value => { if (!saving) setOpen(value); }}><DialogContent className="reserve-correction-dialog">
      <DialogTitle>{component === 'OPENING' ? 'Anfangsbestand korrigieren' : 'Rücklagenkorrektur'}</DialogTitle>
      <DialogDescription>{component === 'OPENING' ? 'Geben Sie den korrigierten Gesamtbestand ein. Die Differenz wird mit Ihrer Begründung im Rücklagenbuch festgehalten.' : 'Erfassen Sie eine begründete Differenz. Positive sonstige Korrekturen vermindern belegte Entnahmen; negative erhöhen sie.'}</DialogDescription>
      <form noValidate onSubmit={save}><fieldset disabled={saving || disabled} onFocus={revealFocusedField} className="select-caption-grid form-grid" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
        <label>Art<Select aria-label="Art" value={component} onChange={e => { setComponent(e.target.value as typeof component); setAmount(e.target.value === 'OPENING' ? amountInputValue(ledger?.opening_balance) : ''); setPayment(''); setUnit(''); setFormError(''); setCost(''); setRegister(''); }}>
          {(['ADJUSTMENT', 'OPENING', 'CONTRIBUTION', 'WITHDRAWAL', 'FUNDING'] as const).map(kind => <option key={kind} value={kind}>{kind === 'OPENING' ? 'Anfangsbestand korrigieren' : componentLabels[kind]}</option>)}
          {ledger?.entries.some(entry => entry.kind === 'UNASSIGNED') && <option value="PAYMENT_ASSIGNMENT">Gebuchte Zuführung</option>}
        </Select></label>
        {component === 'CONTRIBUTION' && <><label>Einheit *<Select required value={unit} onChange={e => setUnit(e.target.value)}>
          <option value="">Bitte wählen</option>
          {ledger?.contribution_headroom?.map(item => <option key={item.unit_id} value={item.unit_id}>{item.unit_number}</option>)}
        </Select></label>
          {unit && <p>Noch zuordenbar: {formatMoney(centsFromDecimal(ledger?.contribution_headroom?.find(item => item.unit_id === unit)?.remaining ?? '0.00'))}</p>}
          <p>Die Zuführungskorrektur ist auf den Rücklagenanteil des gebuchten Hausgelds dieser Einheit begrenzt. Bitte begründen Sie die Zuordnung.</p>
        </>}
        {component === 'PAYMENT_ASSIGNMENT' && ledger?.entries.some(entry => entry.kind === 'UNASSIGNED') &&
          <label>Zahlung ohne Planbezug<Select required value={payment} onChange={e => setPayment(e.target.value)}>
            <option value="">Bitte wählen</option>
            {ledger.entries.filter(entry => entry.kind === 'UNASSIGNED').map(entry =>
              <option key={entry.payment_id} value={entry.payment_id}>{formatDate(entry.date)} · {formatMoney(centsFromDecimal(entry.amount))} · {entry.owner_name || entry.payment_note || 'Ohne Eigentümerzuordnung'}</option>)}
          </Select></label>}
        {component === 'FUNDING' ? sources ? <>
          <label>Gebuchte Auszahlung *<Select aria-label="Gebuchte Auszahlung *" required value={payment} onChange={e => setPayment(e.target.value)}><option value="">Bitte wählen</option>{sources.payments.map(p => <option key={p.id} value={p.id}>{formatDate(p.value_date)} · {formatMoney(centsFromDecimal(p.amount))}{p.note ? ` · ${p.note}` : ''}</option>)}</Select></label>
          <label>Bestätigter Kostenbeleg *<Select aria-label="Bestätigter Kostenbeleg *" required value={cost} onChange={e => setCost(e.target.value)}><option value="">Bitte wählen</option>{reserveCostOptions(sources.costs, cost).map(c => <option key={c.id} value={c.id}>{c.document_number || formatDate(c.invoice_date)} · {formatMoney(centsFromDecimal(c.gross_amount))}</option>)}</Select></label>
          <label>Beschluss-Sammlung *<Select aria-label="Beschluss-Sammlung *" required value={register} onChange={e => setRegister(e.target.value)}><option value="">Bitte wählen</option>{reserveResolutionOptions(sources.register, register).map(r => <option key={r.id} value={r.id}>Nr. {r.sequence_number} · {r.wording.slice(0, 120)}</option>)}</Select></label>
        </> : <p>Finanzierungsbelege werden geladen…</p> : <label>{component === 'OPENING' ? 'Korrigierter Anfangsbestand (gesamt) *' : 'Betrag *'}<input required inputMode="decimal" value={amount} onChange={e => setAmount(e.target.value)} /></label>}
        {(component === 'WITHDRAWAL' || component === 'ADJUSTMENT') &&
          <ReserveEvidenceFields propertyId={propertyId} cost={cost} register={register} onChange={(cost, register) => { setCost(cost); setRegister(register); }} />}
        {component === 'OPENING' && <><p>Anfangsbestand korrigieren: Dies ist nur im ersten Rücklagenjahr vor der Finalisierung zulässig. Aktueller Anfangsbestand: {ledger && formatMoney(centsFromDecimal(ledger.opening_balance))}.</p>
          <p aria-live="polite">Differenz: {openingDifference === null ? 'Bitte geben Sie einen gültigen Gesamtbestand ein.' : `${cents(openingDifference) > 0n ? '+' : ''}${formatMoney(centsFromDecimal(openingDifference))}`}</p></>}
        <div>
          <label>Begründung *<textarea required maxLength={2000} aria-describedby={reasonHintId} value={reason} onChange={e => setReason(e.target.value)} /></label>
          <p id={reasonHintId} className="mt-4 text-sm text-muted-foreground">{reasonPrivacyHint}</p>
        </div>
        {formError && <p role="alert" className="error-text">{formError}</p>}
      </fieldset>
        <div className="form-actions"><button className="btn btn--primary" disabled={saving || disabled || (component === 'FUNDING' && !sources)} type="submit">{saving ? 'Speichern…' : 'Speichern'}</button>
          <button className="btn" disabled={saving} type="button" onClick={() => setOpen(false)}>Abbrechen</button></div>
      </form>
    </DialogContent></Dialog>
  </section>;
}
