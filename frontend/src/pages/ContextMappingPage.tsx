import { headerRow } from "../lib/utils";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { useEffect, useRef, useState } from 'react';
import { formatDate } from '../lib/format';
import { useParams } from 'react-router-dom';
import { ApiError } from '../api/client';
import { contextMappingsApi, type ContextMapping, type MappingStatus } from '../api/contextMappings';
import { BreakableText } from "../components/ui/BreakableText";

export function ContextMappingPage() {
  const { versionId } = useParams<{ versionId: string }>();
  return versionId ? <MappingDetail key={versionId} versionId={versionId} /> : <p>Zuordnung nicht verfügbar.</p>;
}
function MappingDetail({ versionId }: { versionId: string }) {
  const [view, setView] = useState<MappingStatus | null>(null); const [reason, setReason] = useState(''); const [ack, setAck] = useState(false);
  const [receipt, setReceipt] = useState<ContextMapping | null>(null); const [busy, setBusy] = useState(false); const [sending, setSending] = useState(false);
  const [generation, setGeneration] = useState(0); const [submitted, setSubmitted] = useState(false); const [error, setError] = useState<string | null>(null);
  const pending = useRef<{ version: string; reason: string; key: string } | null>(null);
  const alive = useRef(true); useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true); setView(null);
    contextMappingsApi.status(versionId, controller.signal).then(result => { if (!controller.signal.aborted) setView(result); })
      .catch(failure => { if (!controller.signal.aborted) {
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) { pending.current = null; setSubmitted(false); setReason(''); setAck(false); setReceipt(null); }
        setError('Zuordnung derzeit nicht verfügbar. Bitte erneut laden.');
      } }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [versionId, generation]);
  const blocked = busy || sending;
  async function revoke() {
    if (blocked || !view?.can_prepare || (!pending.current && (view.current.state !== 'active' || !reason.trim() || !ack))) return;
    if (!pending.current) pending.current = { version: view.current.id, reason: reason.trim(), key: crypto.randomUUID() };
    const request = pending.current; setSubmitted(true); setSending(true); setError(null);
    try {
      const result = await contextMappingsApi.revoke(request.version, request.reason, request.key);
      if (!alive.current) return;
      pending.current = null; setSubmitted(false); setReason(''); setAck(false); setReceipt(result); setGeneration(n => n + 1);
    } catch (failure) {
      if (!alive.current) return;
      if (failure instanceof ApiError && [401, 403, 404, 409, 422, 428].includes(failure.status)) {
        pending.current = null; setSubmitted(false); setAck(false);
        if ([401, 403, 404].includes(failure.status)) { setView(null); setReason(''); setReceipt(null); }
        setError('Widerruf nicht bestätigt. Prüfen Sie den aktuellen Stand erneut.'); setGeneration(n => n + 1);
      } else setError('Keine bestätigte Antwort erhalten. Senden Sie denselben Widerruf erneut.');
    } finally { if (alive.current) setSending(false); }
  }
  return <div className="intake-journey min-w-0 grid gap-6"><div className={headerRow}><h1>Gespeicherte Zuordnung</h1><button className="btn" disabled={blocked} onClick={() => { setAck(false); setError(null); setGeneration(n => n + 1); }}>Zuordnung neu laden</button></div>
    <p>Diese Zuordnung unterstützt die manuelle Prüfung weiterer Belege. Ein Widerruf beendet die künftige Wiederverwendung auch für frühere Leistungszeiträume.</p>
    <ListState flush loading={busy} error={error} retry={() => setGeneration(n => n + 1)} empty={null} />
    {receipt && <Notice tone="success" confirmation onClose={() => setReceipt(null)}>Widerruf bestätigt, Version {receipt.revision_number}. Maßgeblich für die weitere Verwendung ist der neu geladene aktuelle Zustand.</Notice>}
    {view && <section className="card min-w-0 grid gap-4">
      <h2>Aktueller Zustand: {view.current.state === 'active' ? 'aktiv' : 'widerrufen'}</h2>
      <p>Version {view.current.revision_number}{view.receipt.id !== view.current.id ? ` · geöffneter Nachweis: Version ${view.receipt.revision_number}` : ''}</p>
      <p>{view.current.identifier_kind === 'property_id' ? 'Objekt-ID' : 'Zählernummer'}: <BreakableText>{view.current.identifier_value}</BreakableText></p>
      <p>Leistungszeitraum: {formatDate(view.current.valid_from)} bis {formatDate(view.current.valid_to)}</p>
      <p><a className="link underline" href={`/objekte/${view.current.property_id}`}>Objekt öffnen</a> · <a className="link underline" href={`/berechtigungen/teamrechte/${view.current.scope_id}`}>Abrechnungskreis öffnen</a></p>
      {view.current.state === 'active' && !view.master_current && <p>Die aktuellen Stammdaten unterstützen die Wiederverwendung nicht mehr.</p>}
      {view.can_prepare && (view.current.state === 'active' || submitted) && <>
        <fieldset className="grid gap-4" disabled={blocked || submitted}>
          <label>Begründung des Widerrufs<textarea className="w-full rounded-md border border-input bg-background p-2" maxLength={2000} value={reason} onChange={e => { setReason(e.target.value); setAck(false); }} /></label>
          <label className="choice-hang"><input type="checkbox" checked={ack} onChange={e => setAck(e.target.checked)} /><span>Wiederverwendung dieser Zuordnung beenden.</span></label>
        </fieldset>
        <div className="actions">
          <button className="btn" disabled={blocked || (!submitted && (!reason.trim() || !ack))} onClick={() => void revoke()}>{submitted ? 'Denselben Widerruf erneut senden' : 'Zuordnung widerrufen'}</button>
        </div>
      </>}
    </section>}
  </div>;
}
