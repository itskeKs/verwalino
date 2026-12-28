import { formatDateTime } from "../lib/format";
import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api/client";
import { BreakableText } from "./ui/BreakableText";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

interface ControlEvent { id: string; mode: "compatibility" | "paused"; reason: string; created_at: string }
interface ControlState { mode: "compatibility" | "paused"; event: ControlEvent | null }
const endpoint = "/api/accounting-scopes/control";

export function ScopeControl() {
  const [state, setState] = useState<ControlState | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  // The state also loads when the card opens: only a failure that a press asked for moves the page.
  const [asked, setAsked] = useState(false);
  const replay = useRef({ body: "", key: "" });
  useEffect(() => {
    const controller = new AbortController();
    api.get<ControlState>(endpoint, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setState(value); })
      .catch(e => { if (!controller.signal.aborted) setError(`Status nicht verfügbar: ${errorMessage(e)}`); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [revision]);
  function reload() {
    setAsked(true); setState(null); setError(null); setLoading(true); setRevision(value => value + 1);
  }
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!state || loading || busy || !reason.trim()) return;
    const body = { mode: state.mode === "paused" ? "compatibility" : "paused", expected_event_id: state.event?.id ?? null, reason: reason.trim() };
    const serialized = JSON.stringify(body);
    if (replay.current.body !== serialized) replay.current = { body: serialized, key: crypto.randomUUID() };
    setAsked(true); setBusy(true); setError(null);
    try {
      await api.post<ControlEvent>(endpoint, body, { headers: { "Idempotency-Key": replay.current.key } });
      // A replay receipt can precede a later resume. Only a fresh GET is current.
      setReason(""); reload();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Bereichsbezogene Finanzaktionen">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Bereichsbezogene Finanzaktionen</h2>
      <p>Die Pause stoppt Änderungen und Rechnungsjobs für bereits zugeordnete Finanzbereiche in dieser Organisation. Lesen und Exportieren bleiben mit den vorhandenen Rechten möglich.</p>
      <p>Diese zusätzliche Pause gilt für bereits zugeordnete Finanzbereiche. Den objektbezogenen Quellschutz und die übergreifende Pause steuern Sie unter Bestand prüfen.</p>
    </div>
    {loading && <ListState flush loading error={null} empty={null} />}
    {state && <>
      <div className="grid gap-2 [&>*]:!my-0">
        <p role="status"><strong>{state.mode === "paused" ? "Bereichsbezogene Finanzaktionen pausiert" : "Bereichsbezogene Finanzaktionen nach bestehenden Rechten aktiv"}</strong></p>
        {state.event && <p>Letzte Änderung: {formatDateTime(state.event.created_at)} · <BreakableText>{state.event.reason}</BreakableText></p>}
        <p>Eine Wiederaufnahme verwendet die aktuell gültigen Rechte. Widerrufene Freigaben werden nicht wiederhergestellt.</p>
      </div>
      <form onSubmit={submit}>
        <fieldset disabled={busy || loading} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          <label className="select-caption-stack">Begründung der Betriebsänderung<input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} /></label>
          <div className="actions"><button className="btn" type="submit" disabled={!reason.trim()}>{state.mode === "paused" ? "Bereichsbezogene Finanzaktionen wieder aufnehmen" : "Bereichsbezogene Finanzaktionen pausieren"}</button></div>
        </fieldset>
      </form>
    </>}
    {error && <Notice tone="error" inView={asked}>{error}</Notice>}
    <div className="actions"><button className="btn" type="button" disabled={busy || loading} onClick={reload}>Betriebsstatus neu laden</button></div>
  </section>;
}
