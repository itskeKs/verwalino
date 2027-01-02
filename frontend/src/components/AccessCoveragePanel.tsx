import { Select } from "./ui/select";
import { countOf, formatDateTime } from "../lib/format";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { User } from "../api/types";
import { usePagedList } from "../hooks/usePagedList";
import { AccessGrantProposalPanel } from "./AccessGrantProposalPanel";
import type { ActivationDecision } from "./SourceSecurityPanel";
import { AccessDispositionPanel } from "./AccessDispositionPanel";
import { coverageFindings as findings, coverageKinds as kinds, entryName } from "./accessCoverageLabels";
import { MoreResults } from "./ListSearch";
import { BreakableText } from "./ui/BreakableText";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

interface Review { id: string; reviewed_at: string; finding_count: number }
interface Snapshot { id: string; generated_at: string; manifest_digest: string; item_count: number; finding_count: number; review: Review | null }
interface Grant { grant_id: string; user_id: string; effective_capabilities: string[]; capabilities: string[]; revoked_at?: string | null }
interface Item { id: string; kind: string; resource_id: string; label?: string | null; references: Record<string, unknown>; findings: string[]; audience: Grant[] }

const capabilities: Record<string,string> = { read:"Lesen", prepare:"Vorbereiten", confirm:"Bestätigen", approve:"Freigeben", send:"Senden", export:"Exportieren" };

interface StrictAudience { user_id: string; capabilities: string[] }
function strictAudience(value: unknown): StrictAudience[] | null {
  if (!Array.isArray(value)) return null;
  return value.filter((row): row is StrictAudience => row !== null && typeof row === "object"
    && typeof row.user_id === "string" && Array.isArray(row.capabilities)
    && row.capabilities.every((cap: unknown) => typeof cap === "string"));
}

/** One line per member: what all of their grants allow together. A revoked grant beside another one says nothing. */
function memberRights(audience: Grant[]) {
  const members = new Map<string, Grant[]>();
  for (const grant of audience) members.set(grant.user_id, [...members.get(grant.user_id) ?? [], grant]);
  return [...members].map(([user, grants]) => {
    const rights = [...new Set(grants.flatMap(grant => grant.effective_capabilities))].sort();
    const none = grants.every(grant => grant.revoked_at) ? "Freigabe widerrufen" : "Keine wirksame Berechtigung";
    return { user, rights: rights.map(cap => capabilities[cap] ?? "Unbekannt").join(", ") || none };
  });
}

/** Team members by the names of the users list; two of one name are told apart by their address. */
function useMemberNames() {
  const [users, setUsers] = useState<User[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let live = true;
    api.get<User[]>("/api/users").then(rows => { if (live) setUsers(rows); }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [revision]);
  const called = (user: User) => user.display_name || user.email;
  function name(id: string) {
    if (!users) return failed ? "Teammitglied nicht verfügbar" : "Wird geladen …";
    const user = users.find(row => row.id === id);
    if (!user) return "Teammitglied nicht verfügbar";
    return users.some(row => row.id !== id && called(row) === called(user)) ? `${called(user)} (${user.email})` : called(user);
  }
  return { name, memberLoaded: (id: string) => !!users?.some(user => user.id === id), failed, loading: !users && !failed, reload: () => { setFailed(false); setRevision(value => value + 1); } };
}

function proposal(kind: string): [string,string] | null {
  if (["property","unit"].includes(kind)) return ["/gebaeudedaten-rechte","Datenbereich und Teamfreigaben prüfen"];
  if (kind === "person") return ["/kontaktdaten-rechte","Kontaktdaten-Freigaben prüfen"];
  if (kind === "property_document") return ["/altquellen","Herkunft und Quarantäne prüfen"];
  if (kind === "declaration_import") return ["/berechtigungen/pruefungen/quellen","Quellenfreigaben prüfen"];
  if (kind === "mandate_document") return ["/berechtigungen/pruefungen/mandate","Mandatsquarantäne prüfen"];
  if (kind === "dunning_notice") return ["/berechtigungen/pruefungen/mahnungen","Mahnungsquarantäne prüfen"];
  if (["accounting_scope","bank_account","payment","cost_entry","settlement_run","economic_plan","member"].includes(kind)) return ["/berechtigungen/teamrechte","Abrechnungskreise und Teamfreigaben prüfen"];
  return null;
}

function SnapshotDetail({ snapshot, onReviewed, onDecisionSelected }: { snapshot: Snapshot; onReviewed: () => void; onDecisionSelected?: (decision: ActivationDecision) => void }) {
  const page = usePagedList<Item>(`/api/access-preparation/snapshots/${snapshot.id}/items`);
  const [acknowledged,setAcknowledged] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState<string|null>(null);
  // The entries also load when a stand is opened: only a failure the button asked for moves the page. The flag is set one
  // task after the press, when the reload has cleared the old message, so that the press itself does not scroll to it.
  const [asked,setAsked] = useState(false);
  const [receipt,setReceipt] = useState<Review|null>(null);
  const request = useRef<string|null>(null);
  const inFlight = useRef(false);
  const team = useMemberNames();
  // Nothing is confirmed or proposed before every entry and every member can be read by name.
  const complete = !page.loading && !page.error && !page.nextCursor && !team.loading && !team.failed;
  const reviewed = snapshot.review ?? receipt;
  async function review() {
    if (inFlight.current || !acknowledged || reviewed) return;
    request.current ??= crypto.randomUUID();
    inFlight.current = true; setBusy(true); setError(null);
    try {
      setReceipt(await api.post<Review>(`/api/access-preparation/snapshots/${snapshot.id}/review`,
        { manifest_digest:snapshot.manifest_digest, acknowledged:true }, { headers:{"Idempotency-Key":request.current} }));
      onReviewed();
    } catch (caught) {
      setError(caught instanceof ApiError && caught.status===409 ? "Der Prüfstand ist veraltet oder wurde bereits anders geprüft. Bitte einen neuen Stand erfassen." : "Prüfvermerk nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <section className="grid gap-4 [&>*]:!my-0" aria-label="Gespeicherter Prüfstand">
    <div className="grid gap-2 [&>*]:!my-0">
      <h3>Stand vom {formatDateTime(snapshot.generated_at)}</h3>
      <p>{countOf(snapshot.item_count, "Eintrag", "Einträge")} · {countOf(snapshot.finding_count, "Eintrag", "Einträge")} mit Prüfhilfen oder offenen Punkten</p>
      <p>Dieser gespeicherte Stand ändert sich nicht, die Namen zeigen den heutigen Stand. Freigaben gelten nur entsprechend ihrer aktuellen Gültigkeit. Ein Prüfvermerk löst keine offenen Punkte und aktiviert keine Zugriffsregeln.</p>
    </div>
    <details><summary>Prüfkennung</summary><code className="block break-all">{snapshot.manifest_digest}</code></details>
    <div className="actions"><button className="btn" type="button" disabled={page.loading} onClick={()=>{page.reload();team.reload();setTimeout(()=>setAsked(true));}}>Einträge erneut laden</button></div>
    {page.loading && <ListState flush loading error={null} empty={null} />}
    {page.error && !page.items.length && <Notice tone="error" inView={asked}>Prüfeinträge nicht verfügbar. Bitte erneut laden.</Notice>}
    {team.failed && <Notice tone="error" inView={asked}>Namen der Teammitglieder nicht verfügbar. Bitte die Einträge erneut laden.</Notice>}
    <div className="grid gap-4 [&>*]:!my-0">{page.items.map(item => {
      const next = proposal(item.kind);
      const projected = strictAudience(item.references.strict_audience);
      const name = entryName(item, team.name);
      return <article className="card grid min-w-0 gap-2 [&>*]:!my-0" key={item.id}>
        <h4>{kinds[item.kind] ?? "Quellenbezug"}</h4>{name && <p><BreakableText>{name}</BreakableText></p>}
        {item.findings.length ? <ul className="list-disc pl-5">{item.findings.map(code => <li key={code}>{findings[code] ?? "Dieser Eintrag benötigt eine gesonderte Prüfung."}</li>)}</ul>
          : <p>Keine offenen Befunde in dieser Prüfung. Aktuelle Rechte und fachliche Voraussetzungen werden beim Vorgang erneut geprüft.</p>}
        {memberRights(item.audience).map(member => <p key={member.user}><BreakableText>{team.name(member.user)}</BreakableText>: {member.rights}</p>)}
        {projected && <section className="grid gap-2 [&>*]:!my-0" aria-label="Gemeinsam geprüfte Berechtigungen">
          <h5>Gemeinsam geprüfte Berechtigungen · Vorschau</h5>
          <p>Berücksichtigt die benötigten Quellen, Kontakte und Abrechnungskreise je Teammitglied. Diese Vorschau erteilt keine Freigaben.</p>
          {projected.length ? projected.map(row => <p key={row.user_id}><BreakableText>{team.name(row.user_id)}</BreakableText>: {row.capabilities.map(cap => capabilities[cap] ?? "Unbekannt").join(", ")}</p>)
            : <p>Keine gemeinsam ausreichenden Berechtigungen.</p>}
        </section>}
        {next && <p><Link className="link" to={next[0]}>{next[1]}</Link></p>}
      </article>;
    })}</div>
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length && page.error ? "Prüfeinträge nicht verfügbar. Bitte erneut laden." : null} />
    {reviewed ? <Notice tone="success">Prüfvermerk gespeichert · {formatDateTime(reviewed.reviewed_at)} · Offene Punkte bleiben bestehen.</Notice>
      : <div className="grid gap-4 [&>*]:!my-0">
        <label><input type="checkbox" checked={acknowledged} disabled={busy} onChange={event=>setAcknowledged(event.target.checked)} />
          <span>Ich habe diesen Stand einschließlich Teamfreigaben und offener Punkte geprüft. Dies erteilt keine neuen Berechtigungen.</span></label>
        <div className="actions"><button className="btn" type="button" disabled={!acknowledged || busy || !complete} onClick={()=>void review()}>Stand als geprüft vermerken</button></div>
        {page.nextCursor && <p>Vor dem Prüfvermerk alle Einträge laden.</p>}
      </div>}
    {error && <Notice tone="error" inView>{error}</Notice>}
    <AccessDispositionPanel reviewed={!!reviewed} snapshotId={snapshot.id} generatedAt={snapshot.generated_at} complete={complete} memberName={team.name} memberLoaded={team.memberLoaded} onDecisionSelected={onDecisionSelected} />
    <AccessGrantProposalPanel snapshotId={snapshot.id} digest={snapshot.manifest_digest} items={page.items} complete={complete} reviewed={!!reviewed} memberName={team.name} memberLoaded={team.memberLoaded} />
  </section>;
}

export function AccessCoveragePanel({ onDecisionSelected }: { onDecisionSelected?: (decision: ActivationDecision) => void }) {
  const history = usePagedList<Snapshot>("/api/access-preparation/snapshots", { keepOnReload: true });
  const [selected,setSelected] = useState<string|null>(null);
  const [created,setCreated] = useState<Snapshot|null>(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState<string|null>(null);
  const [asked,setAsked] = useState(false);
  const request = useRef<{key:string; predecessor:string|null}|null>(null);
  const inFlight = useRef(false);
  const active = history.items.find(item=>item.id===selected) ?? (created?.id===selected ? created : null);
  async function capture() {
    if (inFlight.current) return;
    if (!request.current || request.current.predecessor!==selected) request.current = {key:crypto.randomUUID(),predecessor:selected};
    inFlight.current = true; setBusy(true); setError(null);
    try {
      const result = await api.post<Snapshot>("/api/access-preparation/snapshots", {predecessor_id:request.current.predecessor}, {headers:{"Idempotency-Key":request.current.key}});
      setCreated({...result,review:null}); setSelected(result.id); request.current = null; history.reload();
    } catch { setError("Prüfstand nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet."); }
    finally { inFlight.current = false; setBusy(false); }
  }
  return <section className="grid gap-4 [&>*]:!my-0" aria-label="Versionierte Prüfstände">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Prüfstand mit konkreten Zuordnungen</h2>
      <p>Erfasst Zuordnungen, wirksame Freigaben und Prüfhilfen. Quelleninhalte werden hier nicht angezeigt. Das Erfassen und Prüfen eines Stands allein aktiviert keine Zugriffsregeln.</p>
    </div>
    <div className="actions"><button className="btn" type="button" disabled={busy} onClick={()=>void capture()}>Neuen Prüfstand erfassen</button>
      <button className="btn" type="button" disabled={history.loading} onClick={()=>{history.reload();setTimeout(()=>setAsked(true));}}>Gespeicherte Prüfstände laden</button></div>
    {error && <Notice tone="error" inView>{error}</Notice>}
    {history.loading && <ListState flush loading error={null} empty={null} />}
    {history.error && !history.items.length && <Notice tone="error" inView={asked}>Gespeicherte Prüfstände nicht verfügbar. Bitte erneut laden.</Notice>}
    {history.items.length>0 && <label className="select-caption-stack">Gespeicherten Stand auswählen
      <Select className="w-full select-tight" disabled={busy} value={selected ?? ""} onChange={event=>{setSelected(event.target.value || null);setError(null);}}>
        <option value="">Bitte auswählen</option>{history.items.map(row=><option key={row.id} value={row.id}>{formatDateTime(row.generated_at)} · {countOf(row.item_count, "Eintrag", "Einträge")}{row.review ? " · geprüft" : ""}</option>)}
      </Select></label>}
    <MoreResults available={!!history.nextCursor} loading={history.loading} onMore={()=>void history.loadMore()} error={history.items.length && history.error ? "Gespeicherte Prüfstände nicht verfügbar. Bitte erneut laden." : null} />
    {active && <SnapshotDetail key={active.id} snapshot={active} onDecisionSelected={onDecisionSelected} onReviewed={history.reload} />}
  </section>;
}
