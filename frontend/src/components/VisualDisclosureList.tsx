import { countOf, formatDateTime } from "../lib/format";
import { useEffect, useRef, useState } from 'react';
import { ApiError } from '../api/client';
import { visualDisclosureApi, type VisualDisclosure } from '../api/visualDisclosures';
import { managementLabel } from '../lib/domainLabels';
import { BreakableText } from './ui/BreakableText';
import { ListState } from './ui/list-state';
import { Notice } from './ui/notice';

type Props = { endpoint: string; onWithdrawn?: () => void; refreshGeneration?: number; enabled?: boolean; mutationDisabled?: boolean; onPendingChange?: (pending: boolean) => void };
type Withdrawal = { target: string; reason: string; key: string };
export function VisualDisclosureList({ endpoint, refreshGeneration = 0, enabled = true, mutationDisabled = false, onPendingChange, onWithdrawn }: Props) {
  const [items, setItems] = useState<VisualDisclosure[]>([]);
  const [cursor, setCursor] = useState<string | null>(null), [next, setNext] = useState<string | null>(null);
  const [generation, setGeneration] = useState(0), [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<VisualDisclosure | null>(null);
  const [reason, setReason] = useState(''), [ack, setAck] = useState(false);
  const [pending, setPending] = useState<Withdrawal | null>(null), [sending, setSending] = useState(false);
  const [receipt, setReceipt] = useState<VisualDisclosure | null>(null), [error, setError] = useState<string | null>(null);
  // The list also loads when the page opens: only a failure that a press asked for moves the page.
  const [asked, setAsked] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { onPendingChange?.(pending !== null); }, [pending, onPendingChange]);
  useEffect(() => {
    if (!enabled) { setItems([]); setNext(null); setReceipt(null); setLoading(false); return; }
    const controller = new AbortController(); setLoading(true); setItems([]); setNext(null); setReceipt(null);
    visualDisclosureApi.list(endpoint, cursor, controller.signal).then(value => {
      if (!controller.signal.aborted) { setItems(value.items); setNext(value.next_cursor); }
    }).catch(failure => {
      if (!controller.signal.aborted) {
        setError('Freigaben derzeit nicht verfügbar. Bitte erneut laden.');
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) { setSelected(null); setPending(null); }
      }
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [endpoint, cursor, generation, refreshGeneration, enabled]);
  async function withdraw() {
    if (!enabled || mutationDisabled || sending || (!pending && (!selected?.current.can_withdraw || !reason.trim() || !ack))) return;
    const command = pending ?? { target: selected!.current.id, reason: reason.trim(), key: crypto.randomUUID() };
    setPending(command); setSending(true); setAsked(true); setError(null); setReceipt(null);
    try {
      const result = await visualDisclosureApi.withdraw(command.target, command.reason, command.key);
      if (!alive.current) return;
      setPending(null); setSelected(null); setReason(''); setAck(false); setReceipt(result);
      setItems(previous => previous.filter(item => item.current.id !== command.target));
      onWithdrawn?.();
    } catch (failure) {
      if (!alive.current) return;
      if (failure instanceof ApiError && [401, 403, 404, 409, 422, 428].includes(failure.status)) {
        setPending(null); setSelected(null); setItems([]); setError('Widerruf nicht bestätigt. Bitte den aktuellen Freigabestand erneut laden.');
      }
    } finally { if (alive.current) setSending(false); }
  }
  return <section className="grid gap-4 [&>*]:!my-0" aria-label="Freigabeverlauf">
    <div className="actions">
      <button className="btn" disabled={loading || sending} onClick={() => { setAsked(true); setCursor(null); setError(null); if (!pending) setSelected(null); setGeneration(value => value + 1); }}>Freigaben neu laden</button>
    </div>
    {error && <Notice tone="error" inView={asked}>{error}</Notice>}
    {loading ? <ListState flush loading error={null} empty={null} /> : items.length === 0 ? !error && <ListState flush loading={false} error={null} empty="Keine Freigaben auf dieser Ergebnisseite." /> : <ul className="grid gap-4 [&>*]:!my-0">{items.map(item => <li key={item.receipt.id} className="card grid gap-2 [&>*]:!my-0">
      <p>{item.destination ? <><BreakableText>{item.destination.label}</BreakableText> · {managementLabel(item.destination.scope_type)}</> : 'Zielbereich derzeit nicht lesbar'} · {countOf(item.receipt.output_page_count, 'Seite', 'Seiten')}</p>
      <p>{formatDateTime(item.receipt.created_at)} · {item.current.available ? 'Freigegeben' : 'Widerrufen'}</p>
      {item.current.can_download && <div className="actions">
        <a className="btn" href={visualDisclosureApi.content(item.receipt.id)} target="_blank" rel="noreferrer">Freigegebenen Auszug öffnen</a>
      </div>}
      {item.current.available && !item.current.can_download && <p>Zum Öffnen ist die Exportberechtigung im Zielbereich erforderlich.</p>}
      {item.current.can_withdraw && <div className="actions">
        <button className="btn" disabled={!!pending || sending || mutationDisabled} onClick={() => { setSelected(item); setReason(''); setAck(false); setReceipt(null); }}>Freigabe widerrufen</button>
      </div>}
    </li>)}</ul>}
    {next && <div className="actions">
      <button className="btn" disabled={loading || sending || !!pending} onClick={() => { setAsked(true); setError(null); setSelected(null); setCursor(next); }}>Weitere Freigaben</button>
    </div>}
    {(selected || pending) && <div className="card grid gap-4 [&>*]:!my-0" role="group" aria-label="Widerruf prüfen">
      <p>Der Widerruf sperrt den weiteren Abruf dieser Freigabe. Bereits heruntergeladene Dateien bleiben bei ihren Empfängern.</p>
      <fieldset disabled={sending || !!pending} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
        <label className="select-caption-stack">Grund des Widerrufs<input maxLength={1000} value={reason} onChange={event => setReason(event.target.value)} /></label>
        <label className="choice-hang"><input type="checkbox" checked={ack} onChange={event => setAck(event.target.checked)} />Weitere Abrufe dieser Freigabe ausdrücklich sperren.</label>
      </fieldset>
      {pending && !sending && <Notice tone="error" inView>Keine bestätigte Antwort erhalten. Denselben Widerruf erneut senden.</Notice>}
      <div className="actions">
        <button className="btn" disabled={sending || !enabled || mutationDisabled || (!pending && (!ack || !reason.trim()))} onClick={() => void withdraw()}>{pending ? 'Denselben Widerruf erneut senden' : 'Widerruf bestätigen'}</button>
        {!pending && <button className="btn" disabled={sending} onClick={() => setSelected(null)}>Abbrechen</button>}
      </div>
    </div>}
    {receipt && <Notice tone="success" confirmation onClose={() => setReceipt(null)}>Widerruf gespeichert. {receipt.current.kind === 'withdrawn' ? 'Diese Freigabe ist derzeit gesperrt.' : 'Inzwischen besteht ein neuerer Freigabestand. Bitte erneut laden.'}</Notice>}
  </section>;
}
