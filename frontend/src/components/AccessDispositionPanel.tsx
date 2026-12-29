import { countOf, formatDateTime } from "../lib/format";
import { useEffect, useEffectEvent, useMemo, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import { usePagedList } from "../hooks/usePagedList";
import { MoreResults } from "./ListSearch";
import { coverageFindings, coverageKinds, entryName } from "./accessCoverageLabels";
import { BreakableText } from "./ui/BreakableText";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

import type { ActivationDecision } from "./SourceSecurityPanel";

interface Receipt extends ActivationDecision { id: string; accepted_at: string; reason: string; retained_count: number; team_count: number }
interface Status {
  manifest_digest: string; assessment_digest: string; current: boolean; reviewed: boolean; acceptance_available: boolean;
  ready_count: number; retained_count: number; team_count: number; blocker_count: number; active_work_count: number; acceptance: Receipt | null;
}
interface Item { id: string; kind: string; resource_id: string; label?: string | null; findings: string[]; disposition: "READY" | "RETAIN_BLOCKED" | "TEAM_REVIEW" | "BLOCKED" }
const labels = { READY: "Keine zusätzliche Entscheidung erforderlich", RETAIN_BLOCKED: "Nach Umstellung weiterhin gesperrt aufbewahren", TEAM_REVIEW: "Teamzuordnung ausdrücklich prüfen", BLOCKED: "Vor einer Entscheidung zu klären" };

export function AccessDispositionPanel({ snapshotId, generatedAt, reviewed, complete, memberName, memberLoaded, onDecisionSelected }: {
  snapshotId: string; generatedAt: string; reviewed: boolean; complete: boolean; memberName: (id: string) => string; memberLoaded: (id: string) => boolean; onDecisionSelected?: (decision: ActivationDecision) => void;
}) {
  const path = `/api/access-preparation/snapshots/${snapshotId}/disposition`;
  const page = usePagedList<Item>(`${path}/items`);
  const [state, setState] = useState<Status | null>(null);
  const [loading, setLoading] = useState(true);
  const [verified, setVerified] = useState(false);
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [team, setTeam] = useState(false);
  const [retention, setRetention] = useState(false);
  // The reload button stands at the top of a long card, the decision at its end: each refuses where it is.
  const [loadError, setLoadError] = useState<string | null>(null);
  // The load also runs when the card opens: only a failure the button asked for moves the page.
  const [asked, setAsked] = useState(false);
  // Set one task after the press, when the reload of the entries has cleared the old message.
  const [retried, setRetried] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const request = useRef<{ body: string; key: string } | null>(null);
  const inFlight = useRef(false);
  const [revision, setRevision] = useState(0);
  const applyStatus = useEffectEvent((value: Status) => {
    if (state && (state.manifest_digest !== value.manifest_digest || state.assessment_digest !== value.assessment_digest)) {
      setTeam(false); setRetention(false);
    }
    setState(value); setVerified(true);
  });
  useEffect(() => {
    let cancelled = false;
    setLoading(true); setVerified(false); setLoadError(null);
    api.get<Status>(path).then(value => { if (!cancelled) applyStatus(value); })
      .catch(() => { if (!cancelled) setLoadError("Entscheidungsgrundlage nicht verfügbar. Bitte erneut laden."); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [path, reviewed, revision]);
  function reload() {
    if (inFlight.current || loading) return;
    setAsked(true); setLoadError(null); setError(null); setRevision(value => value + 1);
  }
  const allLoaded = state && !page.loading && !page.error && !page.nextCursor
    && page.items.length === state.ready_count + state.retained_count + state.team_count + state.blocker_count;
  const namesLoaded = complete && allLoaded && page.items.every(item => item.kind !== "member" || memberLoaded(item.resource_id));
  async function accept() {
    if (inFlight.current || loading || !verified || !state?.acceptance_available || !namesLoaded || !team || !retention || !reason.trim()) return;
    const body = { manifest_digest: state.manifest_digest, assessment_digest: state.assessment_digest, reason: reason.trim(), team_acknowledged: true, retention_acknowledged: true };
    const serialized = JSON.stringify(body);
    if (request.current?.body !== serialized) request.current = { body: serialized, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); setError(null); setLoadError(null);
    try {
      setReceipt(await api.post<Receipt>(`${path}/accept`, body, { headers: { "Idempotency-Key": request.current.key } }));
      setVerified(false); setTeam(false); setRetention(false);
      try { setState(await api.get<Status>(path)); setVerified(true); }
      catch { setError("Entscheidung gespeichert. Der aktuelle Stand ist nicht bestätigt. Bitte erneut laden."); }
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setVerified(false); setTeam(false); setRetention(false);
        setError("Die Grundlage ist veraltet oder enthält offene Punkte. Bitte erneut laden und bei Bedarf einen neuen Prüfstand erfassen.");
      } else setError("Entscheidung nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");
    } finally { inFlight.current = false; setBusy(false); }
  }
  const saved = state?.acceptance ?? receipt;
  // One object per decision, so that choosing it again does not start the access mode over.
  const choice = useMemo(() => saved && { ...saved, generated_at: generatedAt }, [saved, generatedAt]);
  return <section className="card grid min-w-0 gap-4 [&>*]:!my-0" aria-label="Entscheidung über Altbestände">
    <div className="grid gap-2 [&>*]:!my-0">
      <h3>Entscheidung über Altbestände und Teamzuordnung</h3>
      <p>Diese Entscheidung dokumentiert ausdrücklich beibehaltene Sperren nach einer späteren Umstellung. Sie erteilt keine Freigaben und aktiviert keine Zugriffsregeln. Bereits vorgesehene administrative Quarantäneprüfungen bleiben möglich.</p>
    </div>
    {loadError && <Notice tone="error" inView={asked}>{loadError}</Notice>}
    <div className="actions">
      <button className="btn" type="button" disabled={busy || loading} onClick={() => void reload()}>Entscheidungsgrundlage erneut laden</button>
    </div>
    {(loading || (page.loading && !page.items.length)) && <ListState flush loading error={null} empty={null} />}
    {state && <div className="grid gap-2 [&>*]:!my-0">
      <p>{countOf(state.retained_count, "gesperrter Altbestand", "gesperrte Altbestände")} · {countOf(state.team_count, "Teamzuordnung", "Teamzuordnungen")} · {countOf(state.blocker_count, "offener Eintrag", "offene Einträge")} · {countOf(state.active_work_count, "laufender Vorgang", "laufende Vorgänge")}</p>
      {verified && !state.current && <Notice tone="warning">Dieser Prüfstand ist veraltet. Bitte einen neuen Stand erfassen und prüfen.</Notice>}
      {!reviewed && !state.reviewed && <p>Zuerst den vollständigen Prüfstand als geprüft vermerken.</p>}
      {(state.blocker_count > 0 || state.active_work_count > 0) && <p>Offene Einträge und laufende Vorgänge müssen vor der Entscheidung geklärt werden.</p>}
    </div>}
    {page.error && !page.items.length && <Notice tone="error" inView={retried}><div className="grid gap-2 [&>*]:!my-0"><p>Entscheidungseinträge nicht verfügbar.</p><div className="actions"><button className="btn" type="button" disabled={busy || page.loading} onClick={() => { page.reload(); setTimeout(() => setRetried(true)); }}>Entscheidungseinträge erneut laden</button></div></div></Notice>}
    {page.items.length > 0 && <div className="grid gap-4 [&>*]:!my-0">{page.items.map(item => {
      const name = entryName(item, memberName);
      return <article key={item.id} className="card grid gap-2 [&>*]:!my-0">
        <h4>{coverageKinds[item.kind] ?? "Quellenbezug"}</h4>
        {name && <p><BreakableText>{name}</BreakableText></p>}
        <p>{labels[item.disposition]}</p>
        {item.findings.length > 0 && <ul className="list-disc pl-5">{item.findings.map(code => <li key={code}>{coverageFindings[code] ?? "Dieser Eintrag benötigt eine gesonderte Prüfung."}</li>)}</ul>}
      </article>;
    })}</div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length && page.error ? "Entscheidungseinträge nicht verfügbar." : null} />
    {saved ? <Notice tone="success">Entscheidung gespeichert · {formatDateTime(saved.accepted_at)} · <BreakableText>{saved.reason}</BreakableText>. Diese Entscheidung erteilt keine Freigaben.</Notice> : <>
      <label className="select-caption-stack">Begründung der Altbestandsentscheidung<textarea className="w-full" value={reason} maxLength={2000} disabled={busy} onChange={event => setReason(event.target.value)} /></label>
      <label className="choice-hang"><input type="checkbox" checked={team} disabled={busy || loading || !verified} onChange={event => setTeam(event.target.checked)} /><span>Ich habe die Teamzuordnungen und ausdrücklich erteilten Freigaben geprüft.</span></label>
      <label className="choice-hang"><input type="checkbox" checked={retention} disabled={busy || loading || !verified} onChange={event => setRetention(event.target.checked)} /><span>Ich bestätige, dass die aufgeführten Altbestände nach der Umstellung gesperrt aufbewahrt werden und hierfür keine Freigaben erteilt werden.</span></label>
      {!namesLoaded && <p>Speichern ist erst möglich, wenn alle Einträge und Teammitglieder mit Namen geladen sind. Bitte laden Sie die restlichen Einträge.</p>}
      <div className="actions">
        <button className="btn" type="button" disabled={busy || loading || !verified || !state?.acceptance_available || !namesLoaded || !team || !retention || !reason.trim()} onClick={() => void accept()}>Altbestandsentscheidung speichern</button>
      </div>
    </>}
    {choice && onDecisionSelected && <div className="actions">
      <button className="btn" type="button" disabled={busy || loading || !verified || !state?.current || !allLoaded || !!state.blocker_count || !!state.active_work_count}
        onClick={() => { onDecisionSelected(choice); document.getElementById("zugriffsmodus")?.scrollIntoView({ behavior: "smooth" }); }}>Als Grundlage für die Umstellung auswählen</button>
    </div>}
    {error && <Notice tone="error" inView>{error}</Notice>}
  </section>;
}
