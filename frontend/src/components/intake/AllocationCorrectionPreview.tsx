import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { ApiError } from '../../api/client';
import { centsFromDecimal, formatDate, formatMoney } from '../../lib/format';
import { correctionPreviewApi, visualAllocationApi, allocationReplacementsApi, type CorrectionImpact, type CorrectionPreview } from '../../api/allocationAdoptions';
import { correctionDestination } from './correctionLinks';

const titles: Record<string, string> = { BK_MIETER: 'Betriebskostenabrechnung', WEG_JAHRESABRECHNUNG: 'WEG-Jahresabrechnung', VERMOEGENSBERICHT: 'Vermögensbericht', WIRTSCHAFTSPLAN: 'Wirtschaftsplan' };

export function AllocationCorrectionPreview({ allocationId, reviewId, parentBusy, parentGeneration, sourceVariant = 'original', replacement = false, onDenied, confirmation }: {
  onDenied?: () => void; replacement?: boolean; sourceVariant?: 'original' | 'visual'; allocationId: string; reviewId: string | null; parentBusy: boolean; parentGeneration: number; confirmation?: (preview: CorrectionPreview) => ReactNode;
}) {
  const [preview, setPreview] = useState<CorrectionPreview | null>(null);
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  // A layout effect: the reset is done before the next click. Run a task later, it aborted the request such a click had started.
  useLayoutEffect(() => {
    request.current?.abort(); setPreview(null); setError(null); setBusy(false);
    return () => request.current?.abort();
  }, [allocationId, reviewId, parentBusy, parentGeneration, sourceVariant, replacement]);
  async function load() {
    if (parentBusy || !reviewId || busy) return;
    request.current?.abort(); const controller = new AbortController(); request.current = controller;
    setBusy(true); setPreview(null); setError(null);
    try {
      const value = await (replacement ? allocationReplacementsApi.preview : sourceVariant === 'visual' ? visualAllocationApi.correctionPreview : correctionPreviewApi.get)(allocationId, reviewId, controller.signal);
      if (!controller.signal.aborted) setPreview(value);
    } catch (failure) {
      if (!controller.signal.aborted && failure instanceof ApiError && [401, 403, 404].includes(failure.status)) onDenied?.();
      if (!controller.signal.aborted) setError('Korrekturfolgen nicht vollständig verfügbar. Bitte Berechtigungen und Prüfgrundlage prüfen und erneut laden.');
    } finally { if (!controller.signal.aborted) setBusy(false); }
  }
  return <section className="min-w-0 grid gap-4 border-t border-border pt-4" aria-label="Korrekturfolgen">
    <h3>Korrekturfolgen prüfen</h3>
    <p>{replacement ? 'Dieser neu geprüfte Beleg soll den ausgewählten bisherigen Beleg und alle zugehörigen Teilkosten ersetzen. Vergleichen Sie beide Originale und die Folgen.' : 'Prüfen Sie eine neue vollständige Aufteilung und Behandlung dieses Belegs. Anschließend können Sie die möglichen Folgen mit den bisher bestätigten Teilkosten vergleichen.'}</p>
    <div className="actions">
      <button className="btn" disabled={parentBusy || busy || !reviewId} onClick={() => void load()}>{replacement ? 'Ersetzungsvorschau laden' : 'Korrekturvorschau laden'}</button>
    </div>
    {busy && <p role="status">Prüfe Aufteilung und abhängige Finanzvorgänge…</p>}
    {error && <p role="alert" className="error-text">{error}</p>}
    {!parentBusy && preview && <>
      {!preview.can_review ? <p role="status">Vollständige Korrekturvorschau derzeit nicht möglich. Eine neue aktuelle Prüfung im selben Abrechnungskreis und zugängliche, auswertbare Folgebelege sind erforderlich.</p> : <>
        <div className="grid min-w-0 gap-4 md:grid-cols-2">{([['Bisher bestätigt', preview.old], ['Neu geprüft', preview.proposed]] as const).map(([title, amounts]) => amounts && <div className="min-w-0 grid gap-2" key={title}>
          <h4>{title}</h4><p>{formatMoney(centsFromDecimal(amounts.gross_amount))} · {amounts.costs.length} Teilkosten</p>
          <p>Leistungszeitraum: {formatDate(amounts.service_period_from)} bis {formatDate(amounts.service_period_to)}</p>
          <ol className="grid gap-2">{amounts.costs.map(cost => <li key={cost.position}>Teil {cost.position}: {formatMoney(centsFromDecimal(cost.gross_amount))} · Mieteranteil {cost.tenant_amount != null ? formatMoney(centsFromDecimal(cost.tenant_amount)) : 'nicht angegeben'}</li>)}</ol>
        </div>)}</div>
        <h4>Betroffene Finanzvorgänge</h4>
        {preview.impacts.length === 0 ? <p>Für diese Prüfgrundlage wurden keine betroffenen Finanzvorgänge gefunden.</p> : <CorrectionImpactList items={preview.impacts} />}
        <p role="status">Nur Vorschau: Die bisherigen Kosten bleiben aktiv. Eine Korrektur wurde noch nicht bestätigt.</p>
        {confirmation?.(preview)}
      </>}
    </>}
  </section>;
}

export function CorrectionImpactList({ items }: { items: CorrectionImpact[] }) {
  return <ul className="grid gap-4">{items.map(item => <li className="grid gap-2" key={`${item.kind}:${item.id}`}>
          <a className="link" href={correctionDestination(item)}>{titles[item.run_type] ?? 'Finanzvorgang'} · {formatDate(item.period_start)} bis {formatDate(item.period_end)}</a>
          <p>{item.status === 'draft' ? 'Entwurf' : 'Festgeschrieben'}{item.superseded_by_id ? ' · Nachfolger vorhanden; dessen Abschluss muss geprüft werden.' : ''}</p>
          {item.effects.exact_cost_consumption && <p>Bisherige Teilkosten sind in der gespeicherten Berechnung enthalten.</p>}
          {item.effects.potential_calculation_change && <p>Der bisherige oder neue Leistungszeitraum kann diese Berechnung beeinflussen.</p>}
          {item.effects.coverage_renewal && <p>Deckungserklärung nach der Korrektur erneuern. Dies allein belegt keinen falschen Betrag.</p>}
          {item.effects.source_evidence_review && <p>Eine Deckungserklärung verweist auf das bisher freigegebene Original; Belegnachweis erneut prüfen.</p>}
          <p>{item.follow_up === 'refresh_and_revalidate' ? 'Nach einer Korrektur: Eingaben prüfen, erforderliche Deckung erneuern und neu berechnen.' : 'Nach einer Korrektur: fachliche Gültigkeit und gegebenenfalls eine endgültige Ersatzabrechnung prüfen.'}</p>
        </li>)}</ul>;
}
