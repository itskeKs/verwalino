import { Select } from "../ui/select";
import { formatDateTime } from "../../lib/format";
import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../../api/client';
import { allocationCorrectionsApi, visualAllocationApi, type VisualCorrectionCommand, type CorrectionCommand, type CorrectionPreview, type CorrectionResult } from '../../api/allocationAdoptions';
import { AllocationCorrectionPreview } from './AllocationCorrectionPreview';
import { CorrectionFollowups } from './CorrectionFollowups';
import { exactCents } from '../../api/allocationProposals';
import { centsFromDecimal, formatMoney } from '../../lib/format';
import { BreakableText } from "../ui/BreakableText";

type FinancialCorrection = CorrectionCommand | VisualCorrectionCommand;

export function Confirmation({ preview, reviewId, disabled, submit, replacement = false }: { replacement?: boolean; preview: CorrectionPreview; reviewId: string; disabled: boolean; submit: (body: FinancialCorrection) => void }) {
  const [reason, setReason] = useState('');
  const [costs, setCosts] = useState(false); const [disclosure, setDisclosure] = useState(false); const [followups, setFollowups] = useState(false);
  const [successors, setSuccessors] = useState<Record<string, string>>({});
  const covered = (preview.old?.costs ?? []).flatMap(cost =>
    cost.cost_entry_id && cost.bank_covered_amount ? [{ id: cost.cost_entry_id, position: cost.position, amount: cost.bank_covered_amount }] : []);
  const proposed = (preview.proposed?.costs ?? []).flatMap(line =>
    line.allocation_line_id ? [{ id: line.allocation_line_id, position: line.position, amount: line.gross_amount }] : []);
  const inherited = new Map<string, bigint>();
  for (const cost of covered) {
    const line = successors[cost.id];
    if (line) inherited.set(line, (inherited.get(line) ?? 0n) + (exactCents(cost.amount) ?? 0n));
  }
  const overCapacity = proposed.some(line => inherited.has(line.id) && inherited.get(line.id)! > (exactCents(line.amount) ?? 0n));
  const hasMappings = covered.every(cost => proposed.some(line => successors[cost.id] === line.id));
  const visual = preview.source_variant === 'visual';
  return <div className="grid gap-4">
    <p>Die Bestätigung ersetzt alle bisherigen Teilkosten gemeinsam. Frühere Kosten und Belegversionen bleiben erhalten. Betroffene Finanzvorgänge müssen anschließend gesondert bearbeitet werden.</p>
    {visual && <p>Der bereits aufbewahrte Auszug bleibt der Beleg für diese Korrektur, auch nach Widerruf seiner vorübergehenden Freigabe.</p>}
    <fieldset className="min-w-0 grid gap-4" disabled={disabled}>
      {covered.length > 0 && <div className="grid gap-2">
        <h4>Bankumsätze übernehmen</h4>
        <p>Wählen Sie für jede bereits zugeordnete Position den passenden neuen Teil. Der Bankumsatz bleibt mit der bisherigen Position verknüpft.</p>
        {covered.map(cost => <label key={cost.id} className="select-caption-stack">
          Nachfolger für Teil {cost.position} ({formatMoney(centsFromDecimal(cost.amount))} zugeordnet)
          <Select className="w-full select-padded"
            value={successors[cost.id] ?? ''} onChange={event => setSuccessors(previous => ({ ...previous, [cost.id]: event.target.value }))}>
            <option value="">Neuen Teil wählen</option>
            {proposed.map(line => <option key={line.id} value={line.id}
              disabled={(exactCents(line.amount) ?? 0n) < (exactCents(cost.amount) ?? 0n)}>
              Teil {line.position} · {formatMoney(centsFromDecimal(line.amount))}
            </option>)}
          </Select>
        </label>)}
        {overCapacity && <p role="alert" className="error-text">Die übernommenen Bankumsätze übersteigen den Betrag eines neuen Teils.</p>}
      </div>}
      <label className="block">{replacement ? 'Begründung der Belegersetzung' : 'Begründung der Korrektur'}<textarea className="block w-full min-w-0 rounded-md border border-input bg-background px-3 py-2" maxLength={2000} value={reason} onChange={event => { setReason(event.target.value); setCosts(false); setDisclosure(false); setFollowups(false); }} /></label>
      <label className="choice-hang"><input type="checkbox" checked={costs} onChange={event => setCosts(event.target.checked)} /><span>Alle neuen Teilkosten, Beträge und Verteilungen geprüft; gemeinsam ersetzen.</span></label>
      <label className="choice-hang"><input type="checkbox" checked={disclosure} onChange={event => setDisclosure(event.target.checked)} /><span>{visual ? 'Aufbewahrten Auszug geprüft; dieselben Seiten als dauerhaften Beleg der Korrektur bestätigen.' : replacement ? 'Bisheriges und neues Original verglichen; der neue Beleg ersetzt den bisherigen und wird im Abrechnungskreis dauerhaft aufbewahrt.' : 'Vollständiges Original geprüft; neue Belegversion im Abrechnungskreis freigeben.'}</span></label>
      <label className="choice-hang"><input type="checkbox" checked={followups} onChange={event => setFollowups(event.target.checked)} /><span>Alle angezeigten Folgen geprüft; erforderliche Folgearbeiten bleiben offen.</span></label>
    </fieldset>
    <div className="actions">
      <button className="btn" disabled={disabled || !reason.trim() || !costs || !disclosure || !followups || !hasMappings || overCapacity || !preview.preview_digest || (visual && !preview.visual_content_sha256)} onClick={() => submit({ treatment_review_id: reviewId, preview_digest: preview.preview_digest!, reason: reason.trim(), costs_confirmed: true, ...(visual ? { visual_content_sha256: preview.visual_content_sha256!, retained_visual_source_reviewed: true as const } : { whole_original_disclosure_reviewed: true as const }), downstream_followups_reviewed: true, ...(covered.length ? { bank_coverage_successors: successors } : {}) })}>{replacement ? 'Beleg und alle Teilkosten verbindlich ersetzen' : 'Gesamte Aufteilung verbindlich korrigieren'}</button>
    </div>
  </div>;
}

export function AllocationCorrectionPanel({ allocationId, reviewId, parentBusy, parentGeneration, receipt, onConfirmed, sourceVariant = 'original' }: {
  sourceVariant?: 'original' | 'visual'; allocationId: string | null; reviewId: string | null; parentBusy: boolean; parentGeneration: number;
  receipt: CorrectionResult | null; onConfirmed: () => void;
}) {
  const [sending, setSending] = useState(false); const [unknown, setUnknown] = useState(false);
  const [error, setError] = useState<string | null>(null); const [generation, setGeneration] = useState(0);
  const pending = useRef<{ predecessor: string; body: FinancialCorrection; key: string } | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function send(body?: FinancialCorrection) {
    if (sending || parentBusy) return;
    if (!pending.current) {
      if (!body || !allocationId) return;
      pending.current = { predecessor: allocationId, body, key: crypto.randomUUID() };
    }
    const request = pending.current; setSending(true); setError(null);
    try {
      if ('retained_visual_source_reviewed' in request.body) await visualAllocationApi.correct(request.predecessor, request.body, request.key);
      else await allocationCorrectionsApi.create(request.predecessor, request.body, request.key);
      if (!alive.current) return;
      pending.current = null; setUnknown(false); onConfirmed();
    } catch (failure) {
      if (!alive.current) return;
      if (failure instanceof ApiError && [401, 403, 404, 409, 422, 428].includes(failure.status)) {
        pending.current = null; setUnknown(false);
        setError(failure.status === 409 ? 'Die Korrekturgrundlage hat sich geändert. Vorschau neu laden und vollständig prüfen.' : 'Korrektur nicht bestätigt. Bitte Angaben und Berechtigungen prüfen.');
        onConfirmed();
      } else {
        setUnknown(true); setError('Keine bestätigte Antwort erhalten. Senden Sie dieselbe Korrektur erneut, um ihren Ausgang festzustellen.');
      }
    } finally { if (alive.current) { setSending(false); setGeneration(value => value + 1); } }
  }
  return <div className="min-w-0 grid gap-4">
    {!parentBusy && receipt && <section className="grid gap-4" aria-label="Bestätigte Korrektur">
      <h3>Aufteilung korrigiert</h3><p>{formatDateTime(receipt.receipt.confirmed_at)} · {receipt.allocation.cost_count} neue Teilkosten</p>
      <p><BreakableText>{receipt.receipt.reason}</BreakableText></p>
      <a className="link" href={`/belege/${receipt.allocation.source_document_id}`}>Freigegebene Belegversion der Korrektur öffnen</a>
      {receipt.receipt.impacts.length ? <p>Prüfen Sie den aktuellen Bearbeitungsstand der betroffenen Finanzvorgänge.</p> : <p>Für diese Korrektur wurden keine betroffenen Finanzvorgänge festgestellt.</p>}
    </section>}
    <CorrectionFollowups items={receipt?.receipt.impacts ?? []} parentBusy={parentBusy} generation={parentGeneration} />
    {error && <p role="alert" className="error-text">{error}</p>}
    {sending && <p role="status">Bestätige vollständige Korrektur…</p>}
    {unknown && <div className="actions">
      <button className="btn" disabled={sending || parentBusy} onClick={() => void send()}>Dieselbe Korrektur erneut senden</button>
    </div>}
    {allocationId && <AllocationCorrectionPreview sourceVariant={sourceVariant} allocationId={allocationId} reviewId={reviewId} parentBusy={parentBusy || sending || unknown} parentGeneration={parentGeneration + generation}
      confirmation={preview => reviewId && <Confirmation key={preview.preview_digest} preview={preview} reviewId={reviewId} disabled={parentBusy || sending || unknown} submit={body => void send(body)} />} />}
  </div>;
}
