import { formatDateTime, formatDecimal } from "../lib/format";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import { BreakableText } from "./ui/BreakableText";
import { DataTable } from "./ui/table";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

interface Policy { enabled: boolean; max_cost_usd: string; window_minutes: number; reservation_seconds: number }
interface Review { id: string; reviewed_at: string; reason: string; policy: Policy; policy_digest: string }
interface Status { policy: Policy; policy_digest: string; review: Review | null; matches_reviewed_policy: boolean }
const path = "/api/access-preparation/runtime-budget";

export function RuntimeBudgetPanel() {
  const [state, setState] = useState<Status | null>(null);
  const [reason, setReason] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [verified, setVerified] = useState(false);
  // The reload button stands at the top of the card, the review at its end: each refuses where it is.
  const [loadError, setLoadError] = useState<string | null>(null);
  // The load also runs when the card opens: only a failure the button asked for moves the page.
  const [asked, setAsked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Review | null>(null);
  const request = useRef<{ body: string; key: string } | null>(null);
  const inFlight = useRef(false);

  useEffect(() => {
    let cancelled = false;
    api.get<Status>(path).then(value => {
      if (!cancelled) { setState(value); setVerified(true); }
    }).catch(() => {
      if (!cancelled) setLoadError("Budgetregel nicht verfügbar. Bitte erneut laden.");
    }).finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, []);

  async function reload() {
    if (inFlight.current || loading) return;
    inFlight.current = true; setAsked(true); setLoading(true); setError(null); setLoadError(null); setVerified(false); setAcknowledged(false);
    try { setState(await api.get<Status>(path)); setVerified(true); }
    catch { setLoadError("Budgetregel nicht verfügbar. Bitte erneut laden."); }
    finally { inFlight.current = false; setLoading(false); }
  }

  async function review() {
    if (inFlight.current || loading || !verified || !state || !acknowledged || !reason.trim()) return;
    const body = { expected_review_id: state.review?.id ?? null, policy_digest: state.policy_digest, reason: reason.trim(), acknowledged: true };
    const serialized = JSON.stringify(body);
    if (request.current?.body !== serialized) request.current = { body: serialized, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); setError(null); setLoadError(null);
    try {
      const saved = await api.post<Review>(`${path}/review`, body, { headers: { "Idempotency-Key": request.current.key } });
      setReceipt(saved); setVerified(false); setAcknowledged(false);
      try { setState(await api.get<Status>(path)); setVerified(true); }
      catch { setError("Prüfvermerk gespeichert. Der aktuelle Stand konnte nicht bestätigt werden. Bitte erneut laden."); }
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setVerified(false); setAcknowledged(false);
        setError("Die Budgetregel oder ihr Prüfstand hat sich geändert. Bitte erneut laden und prüfen.");
      } else setError("Prüfvermerk nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");
    } finally { inFlight.current = false; setBusy(false); }
  }

  return <section className="card grid min-w-0 gap-4 [&>*]:!my-0" aria-label="Budget für Wissensauskünfte">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Budget für Wissensauskünfte</h2>
      <p>Prüfen Sie die im laufenden System konfigurierte Budgetregel. Die Bestätigung speichert diese Grenze für Wissensauskünfte und einen Prüfvermerk.</p>
    </div>
    {loadError && <Notice tone="error" inView={asked}>{loadError}</Notice>}
    <div className="actions">
      <button type="button" className="btn" disabled={busy || loading} onClick={() => void reload()}>Budgetregel erneut laden</button>
    </div>
    {loading && <ListState flush loading error={null} empty={null} />}
    {state && <>
      <DataTable staticRows aria-label="Budgetregel">
        <tbody>
          <tr><th scope="row">Wissensauskünfte konfiguriert</th><td>{state.policy.enabled ? "Ein" : "Aus"}</td></tr>
          <tr><th scope="row">Budgetgrenze pro Organisation</th><td><BreakableText>{`${formatDecimal(state.policy.max_cost_usd)} USD`}</BreakableText></td></tr>
          <tr><th scope="row">Budgetzeitraum</th><td>{state.policy.window_minutes} Minuten</td></tr>
          <tr><th scope="row">Reservierungsdauer</th><td>{state.policy.reservation_seconds} Sekunden</td></tr>
        </tbody>
      </DataTable>
      {verified && <p>{state.matches_reviewed_policy ? "Die aktuelle Budgetregel ist geprüft." : "Die aktuelle Budgetregel benötigt eine ausdrückliche Prüfung."}</p>}
      {state.review && <p>Letzter Prüfvermerk vom {formatDateTime(state.review.reviewed_at)} · <BreakableText>{state.review.reason}</BreakableText></p>}
      {!state.matches_reviewed_policy && <>
        <label className="select-caption-stack">Begründung der Budgetprüfung
          <textarea className="w-full" value={reason} maxLength={2000} disabled={busy || loading} onChange={event => setReason(event.target.value)} />
        </label>
        <label className="flex items-start gap-2"><input type="checkbox" checked={acknowledged} disabled={busy || loading || !verified} onChange={event => setAcknowledged(event.target.checked)} />
          <span>Ich habe die angezeigte Budgetregel einschließlich Zeitraum und Reservierungsdauer geprüft.</span>
        </label>
        <div className="actions">
          <button type="button" className="btn" disabled={busy || loading || !verified || !acknowledged || !reason.trim()} onClick={() => void review()}>Budgetregel bestätigen</button>
        </div>
      </>}
    </>}
    {receipt && <Notice tone="success" sticky onClose={() => setReceipt(null)}>Prüfvermerk gespeichert · {formatDateTime(receipt.reviewed_at)} · <BreakableText>{receipt.reason}</BreakableText></Notice>}
    {error && <Notice tone="error" inView>{error}</Notice>}
  </section>;
}
