import { formatDateTime } from "../lib/format";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import { BreakableText } from "./ui/BreakableText";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

import { sourceSecurityLabels as names, type SourceSecurityMode as Mode } from "../lib/sourceSecurity";
export interface ActivationDecision { id: string; snapshot_id: string; generated_at: string; manifest_digest: string; assessment_digest: string }
interface Receipt { id: string; target_mode: Mode; changed_at: string; reason: string }
interface Status { mode: Mode; changed_at: string | null; last_transition: Receipt | null }
interface Evidence { current: boolean; reviewed: boolean; blocker_count: number; active_work_count: number; acceptance: ActivationDecision | null; manifest_digest: string; assessment_digest: string }
const path = "/api/access-preparation/source-security";

export function SourceSecurityPanel({ decision }: { decision: ActivationDecision | null }) {
  const [selection, setSelection] = useState({ decision, generation: 0 });
  if (selection.decision !== decision) {
    setSelection({ decision, generation: selection.generation + 1 });
  }
  return <SourceSecurityControl key={selection.generation} decision={decision} />;
}

function SourceSecurityControl({ decision }: { decision: ActivationDecision | null }) {
  const [state, setState] = useState<Status | null>(null);
  const [eligible, setEligible] = useState(false);
  const [verified, setVerified] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [ack, setAck] = useState(false);
  // What could not be read stands at the reload button at the top, the refusal of a change below its button at the end.
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [revision, setRevision] = useState(0);
  const request = useRef<{ serialized: string; key: string } | null>(null);
  const inFlight = useRef(false);
  useEffect(() => {
    let cancelled = false;
    async function read() {
      try {
        const current = await api.get<Status>(path);
        if (cancelled) return;
        setState(current); setVerified(true);
        // Pausing stays available even if snapshot or budget checks are unavailable.
        if (current.mode !== "ENFORCED" && decision) {
          try {
            const evidence = await api.get<Evidence>(`/api/access-preparation/snapshots/${decision.snapshot_id}/disposition`);
            if (!cancelled) {
              const valid = evidence.current && evidence.reviewed && evidence.blocker_count === 0 && evidence.active_work_count === 0
                && evidence.acceptance?.id === decision.id && evidence.manifest_digest === decision.manifest_digest && evidence.assessment_digest === decision.assessment_digest;
              setEligible(valid);
              if (!valid) setLoadError("Die ausgewählte Grundlage ist nicht mehr aktuell. Bitte einen neuen Prüfstand erfassen, prüfen und annehmen.");
            }
          } catch { if (!cancelled) setLoadError("Aktivierungsgrundlage nicht verfügbar. Bitte erneut laden."); }
        }
      } catch { if (!cancelled) setLoadError("Aktueller Zugriffsmodus nicht verfügbar. Bitte erneut laden."); }
      finally { if (!cancelled) setLoading(false); }
    }
    void read();
    return () => { cancelled = true; };
  }, [decision, revision]);
  function reload() {
    if (inFlight.current || loading) return;
    setVerified(false); setEligible(false); setAck(false); setLoading(true); setError(null); setLoadError(null); setRevision(value => value + 1);
  }
  const pause = state?.mode === "ENFORCED";
  const allowed = verified && (pause || eligible);
  const action = pause ? "Aktionen pausieren" : state?.mode === "PAUSED" ? "Aktionen wieder aufnehmen" : "Zugriffsregeln aktivieren";
  async function submit() {
    if (inFlight.current || loading || !allowed || !state || !ack || !reason.trim()) return;
    const body = { target_mode: pause ? "PAUSED" : "ENFORCED", expected_mode: state.mode, expected_changed_at: state.changed_at,
      expected_transition_id: state.last_transition?.id ?? null, acceptance_id: pause ? null : decision?.id,
      manifest_digest: pause ? null : decision?.manifest_digest, assessment_digest: pause ? null : decision?.assessment_digest,
      reason: reason.trim(), acknowledged: true };
    const serialized = JSON.stringify(body);
    if (request.current?.serialized !== serialized) request.current = { serialized, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); setError(null); setLoadError(null);
    try {
      setReceipt(await api.post<Receipt>(`${path}/transitions`, body, { headers: { "Idempotency-Key": request.current.key } }));
      setVerified(false); setEligible(false); setAck(false);
      try { setState(await api.get<Status>(path)); setVerified(true); }
      catch { setError("Entscheidung gespeichert. Der aktuelle Zugriffsmodus ist nicht bestätigt. Bitte erneut laden."); }
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setVerified(false); setEligible(false); setAck(false);
        setError("Zustand oder Prüfgrundlage hat sich geändert. Bitte erneut laden und die Entscheidung neu prüfen.");
      } else setError("Umstellung nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <section id="zugriffsmodus" className="card grid min-w-0 gap-4 [&>*]:!my-0" aria-label="Zugriffsmodus steuern">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Zugriffsmodus</h2>
      {state && <p>{verified ? "Aktueller Modus" : "Zuletzt gelesener Modus"}: <strong>{names[state.mode]}</strong></p>}
      <p>Die Aktivierung setzt die geprüften Daten- und Quellenrechte durch. Eine Rückkehr zum bisherigen Zugriff ist danach ausgeschlossen. Pausieren stoppt Aktionen und behält die eingeschränkten Leserechte bei.</p>
    </div>
    {loading && <ListState flush loading error={null} empty={null} />}
    {loadError && <Notice tone="error" inView={revision > 0}>{loadError}</Notice>}
    <div className="actions">
      <button className="btn" type="button" disabled={busy || loading} onClick={reload}>Zugriffsmodus erneut laden</button>
    </div>
    {!pause && <>{decision ? <p>Ausgewählter Prüfstand: Stand vom {formatDateTime(decision.generated_at)}</p>
      : <p>Zum Aktivieren oder Wiederaufnehmen unten einen aktuellen Prüfstand prüfen, die Altbestandsentscheidung speichern und als Grundlage auswählen.</p>}
      {state?.mode === "PAUSED" && <p>Die Wiederaufnahme benötigt einen neuen Prüfstand nach der letzten Pause.</p>}</>}
    <label className="select-caption-stack">Begründung der Umstellung<textarea className="w-full" maxLength={2000} value={reason} disabled={busy} onChange={event => setReason(event.target.value)} /></label>
    <label className="choice-hang"><input type="checkbox" checked={ack} disabled={busy || loading || !allowed} onChange={event => setAck(event.target.checked)} /><span>{pause
      ? "Ich bestätige die Pause der Aktionen bei weiterhin eingeschränkten Leserechten."
      : "Ich bestätige die Umstellung anhand des ausgewählten Prüfstands und die dauerhafte Durchsetzung der geprüften Zugriffsregeln."}</span></label>
    <div className="actions">
      <button className="btn" type="button" disabled={busy || loading || !allowed || !ack || !reason.trim()} onClick={() => void submit()}>{action}</button>
    </div>
    {receipt && <Notice tone="success" confirmation onClose={() => setReceipt(null)}>Entscheidung gespeichert: {names[receipt.target_mode]} · {formatDateTime(receipt.changed_at)} · <BreakableText>{receipt.reason}</BreakableText>. Der aktuelle Modus wird gesondert angezeigt.</Notice>}
    {error && <Notice tone="error" inView>{error}</Notice>}
  </section>;
}
