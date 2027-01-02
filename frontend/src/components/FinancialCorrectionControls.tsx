import { useEffect, useRef, useState } from 'react';
import { formatDate } from '../lib/format';
import { Notice } from './ui/notice';
import { Link } from 'react-router-dom';
import { ApiError } from '../api/client';
import { createSettlementCorrection, getWegRun } from '../api/endpoints';
import { financialCorrectionsApi, type PlanSuccessorPreview, type PlanSuccessorSelection } from '../api/financialCorrections';
import type { WegRun } from '../api/types';

export function FinancialCorrectionControls({ run }: { run: WegRun }) {
  const [busy, setBusy] = useState(false); const [unknown, setUnknown] = useState(false);
  const [successor, setSuccessor] = useState(run.superseded_by_id);
  const [confirmed, setConfirmed] = useState(false); const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  if (run.status !== 'finalized') return null;
  const base = run.run_type === 'VERMOEGENSBERICHT' ? '/vermoegensberichte/' : '/weg-abrechnungen/';
  async function create() {
    if (busy || !confirmed || successor || unknown) return;
    setBusy(true); setError(null);
    try { const result = await createSettlementCorrection(run.id); if (alive.current) setSuccessor(result.id); }
    catch (failure) {
      if (!alive.current) return;
      setConfirmed(false);
      // A refusal for the period (#1067) is a known outcome: nothing was created, and the server says why.
      if (failure instanceof ApiError && failure.status === 409 && failure.code === 'settlement_period_conflict') setError(failure.message);
      else if (failure instanceof ApiError && [401, 403, 404, 422].includes(failure.status)) setError('Korrektur derzeit nicht zulässig oder nicht zugänglich. Vorgang erneut öffnen.');
      else { setUnknown(true); setError('Ausgang noch nicht bestätigt. Prüfen Sie zuerst, ob ein Korrekturentwurf angelegt wurde.'); }
    } finally { if (alive.current) setBusy(false); }
  }
  async function recover() {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const current = await getWegRun(run.id);
      if (alive.current) { setSuccessor(current.superseded_by_id); setUnknown(false); setConfirmed(false); }
    } catch { if (alive.current) setError('Der Ausgang ist derzeit nicht prüfbar. Bitte erneut versuchen.'); }
    finally { if (alive.current) setBusy(false); }
  }
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Finanzvorgang korrigieren">
    <h2>Korrektur</h2>
    {successor ? <Link className="link" to={base + successor}>Korrekturvorgang öffnen</Link> : <>
      <p>Ein neuer Entwurf übernimmt Objekt und Zeitraum. Eingaben, Datengrundlage und Berechnung müssen erneut geprüft werden. Das festgeschriebene Original bleibt erhalten.</p>
      {!unknown && <><label className="choice-hang"><input type="checkbox" disabled={busy} checked={confirmed} onChange={event => setConfirmed(event.target.checked)} /><span>Neuen Korrekturentwurf für diesen Vorgang anlegen.</span></label>
        <div className="actions">
          <button className="btn" disabled={busy || !confirmed} onClick={() => void create()}>Korrekturentwurf anlegen</button>
        </div></>}
    </>}
    {unknown && <div className="actions">
      <button className="btn" disabled={busy} onClick={() => void recover()}>Ausgang der Korrektur prüfen</button>
    </div>}
    {busy && <p role="status">Korrektur wird geprüft…</p>}
    {error && <Notice tone="error">{error}</Notice>}
  </section>;
}

export function PlanSuccessorSelector({ runId, onApplied, disabled = false, onBlockedChange }: {
  runId: string; onApplied: () => void; disabled?: boolean; onBlockedChange?: (blocked: boolean) => void;
}) {
  const [preview, setPreview] = useState<PlanSuccessorPreview | null>(null);
  const [pending, setPending] = useState<PlanSuccessorSelection | null>(null);
  const [reason, setReason] = useState(''); const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false); const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null); const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; request.current?.abort(); }; }, []);
  useEffect(() => { onBlockedChange?.(busy || !!pending); }, [busy, pending, onBlockedChange]);
  useEffect(() => () => onBlockedChange?.(false), [onBlockedChange]);
  async function load() {
    if (disabled || busy || pending) return;
    const controller = new AbortController(); request.current = controller;
    setBusy(true); setPreview(null); setConfirmed(false); setError(null);
    try { const result = await financialCorrectionsApi.previewPlan(runId, controller.signal); if (!controller.signal.aborted) setPreview(result); }
    catch { if (!controller.signal.aborted) setError('Kein vollständig zugänglicher, festgeschriebener Nachfolger mit passendem Abrechnungskontext verfügbar. Wirtschaftsplan prüfen.'); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }
  async function apply() {
    if (disabled || busy) return;
    const command = pending ?? (preview?.successor_id && confirmed && reason.trim() ? {
      expected_plan_id: preview.current_plan_id, successor_id: preview.successor_id, reason: reason.trim(), confirmed: true as const,
    } : null);
    if (!command) return;
    setPending(command); setBusy(true); setError(null);
    try { await financialCorrectionsApi.selectPlan(runId, command); if (alive.current) { setPending(null); onApplied(); } }
    catch (failure) {
      if (!alive.current) return;
      if (failure instanceof ApiError && [401, 403, 404, 409, 422].includes(failure.status)) {
        setPending(null); setPreview(null); setConfirmed(false); setError('Übernahme nicht bestätigt. Aktuellen Nachfolger erneut prüfen.');
      } else setError('Keine bestätigte Antwort erhalten. Dieselbe Auswahl erneut senden, um ihren Ausgang festzustellen.');
    } finally { if (alive.current) setBusy(false); }
  }
  return <section className="card grid gap-4 min-w-0 [&>*]:!my-0" aria-label="Korrigierten Wirtschaftsplan auswählen">
    <h2>Wirtschaftsplan prüfen</h2>
    <div className="actions">
      <button className="btn" disabled={disabled || busy || !!pending} onClick={() => void load()}>Nachfolger des Wirtschaftsplans prüfen</button>
    </div>
    {preview && !preview.successor_id && <p role="status">Der verknüpfte Wirtschaftsplan ist aktuell.</p>}
    {preview?.successor_id && <>
      <p>Festgeschriebener Nachfolger für {preview.plan_year} · {formatDate(preview.period_start)} bis {formatDate(preview.period_end)}</p>
      <a className="link" href={`/wirtschaftsplaene/${preview.successor_id}`} target="_blank" rel="noreferrer">Nachfolger prüfen</a>
      <fieldset disabled={disabled || busy || !!pending} className="grid min-w-0 gap-4 [&>*]:!my-0">
        <legend>Nachfolger übernehmen</legend>
        <p>Die bisherige Entwurfsberechnung wird zurückgesetzt. Prüfen Sie anschließend Zahlungen und Datengrundlage und berechnen Sie erneut.</p>
        <label className="select-caption-stack">Grundlage der Auswahl<textarea className="block w-full" maxLength={2000} value={reason} onChange={event => { setReason(event.target.value); setConfirmed(false); }} /></label>
        <label className="choice-hang"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} /><span>Nachfolger und seine Soll-Vorschüsse für diesen Abrechnungskontext geprüft.</span></label>
        <div className="actions">
          <button className="btn" disabled={disabled || busy || !!pending || !confirmed || !reason.trim()} onClick={() => void apply()}>Geprüften Wirtschaftsplan übernehmen</button>
        </div>
      </fieldset>
    </>}
    {pending && <div className="actions">
      <button className="btn" disabled={disabled || busy} onClick={() => void apply()}>Dieselbe Planauswahl erneut senden</button>
    </div>}
    {busy && <p role="status">Wirtschaftsplan wird geprüft…</p>}
    {error && <Notice tone="error">{error}</Notice>}
  </section>;
}
