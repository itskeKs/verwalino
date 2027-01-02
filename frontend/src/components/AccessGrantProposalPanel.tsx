import { DateTimeField } from "./ui/date-field";
import { Select } from "./ui/select";
import { formatDateTime } from "../lib/format";
import { roleLabel } from "../lib/roles";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import { BreakableText } from "./ui/BreakableText";
import { ListState } from "./ui/list-state";
import { entryName } from "./accessCoverageLabels";
import { Notice } from "./ui/notice";

export interface CoverageGrantItem {
  id: string; kind: string; resource_id: string; label?: string|null; references: Record<string, unknown>;
  audience: {grant_id: string; user_id: string; capabilities: string[]; revoked_at?: string|null}[];
}
interface Change { domain_kind: string; audience_id: string; user_id: string; expected_grant_id: string|null; capabilities: string[]; expires_at: string|null }
interface Acceptance { id: string; accepted_at: string; results: {grant_id: string|null; revoked_grant_id: string|null}[] }
interface Proposal { id: string; changes: Change[]; proposal_digest: string; acceptance: Acceptance|null }
const labels: Record<string,string> = { financial:"Finanzdaten",property:"Gebäudedaten",person:"Kontaktdaten",read:"Lesen",prepare:"Vorbereiten",confirm:"Bestätigen",approve:"Freigeben",send:"Senden",export:"Exportieren" };
const allowed: Record<string,string[]> = { financial:["read","prepare","confirm","approve","send","export"],property:["read","prepare","approve","export"],person:["read","prepare","export"] };
function target(item: CoverageGrantItem) {
  if (item.kind==="accounting_scope") return {kind:"financial",id:item.resource_id};
  if (["property","person"].includes(item.kind) && typeof item.references.domain_id==="string") return {kind:item.kind,id:item.references.domain_id};
  return null;
}

function isFuture(date: Date) {
  return date.getTime() > Date.now();
}

function areaFor(entries: CoverageGrantItem[], change: Change) {
  return entries.find(item => {
    const area = target(item);
    return area?.kind === change.domain_kind && area.id === change.audience_id;
  });
}

export function AccessGrantProposalPanel({snapshotId,digest,items,complete,reviewed,memberName,memberLoaded}: {
  snapshotId:string; digest:string; items:CoverageGrantItem[]; complete:boolean; reviewed:boolean; memberName:(id:string)=>string; memberLoaded:(id:string)=>boolean;
}) {
  const [proposal,setProposal] = useState<Proposal|null>(null);
  const [loaded,setLoaded] = useState(false);
  const [reload,setReload] = useState(0);
  const [busy,setBusy] = useState(false);
  // Load, entry and save refuse at their own button: the list of entries stands between them.
  const [loadError,setLoadError] = useState<string|null>(null);
  const [addError,setAddError] = useState<string|null>(null);
  const [error,setError] = useState<string|null>(null);
  const [changes,setChanges] = useState<Change[]>([]);
  const [selected,setSelected] = useState("");
  const [member,setMember] = useState("");
  const [action,setAction] = useState("set");
  const [caps,setCaps] = useState<string[]>(["read"]);
  const [expiry,setExpiry] = useState("");
  const [ack,setAck] = useState(false);
  const request = useRef<{body:string;key:string}|null>(null);
  const acceptKey = useRef<string|null>(null);
  const inFlight = useRef(false);
  useEffect(()=>{
    let live = true;
    api.get<Proposal|null>(`/api/access-preparation/snapshots/${snapshotId}/grant-proposal`).then(row=>{
      if(live){setProposal(row);setLoaded(true);setLoadError(null);}
    }).catch(()=>{if(live){setLoaded(false);setLoadError("Gespeicherter Vorschlag nicht verfügbar. Bitte erneut laden.");}});
    return ()=>{live=false;};
  },[snapshotId,reload]);
  const entries = items.filter(item=>target(item));
  const members = items.filter(item=>item.kind==="member");
  const namesLoaded = complete && proposal?.changes.every(change => areaFor(entries, change) && memberLoaded(change.user_id));
  const entry = entries.find(item=>item.id===selected);
  const audience = entry ? target(entry) : null;
  const person = members.find(item=>item.resource_id===member);
  const previous = entry?.audience.find(g=>g.user_id===member && !g.revoked_at);
  const choices = audience ? allowed[audience.kind].filter(cap=>["OWNER_ADMIN","CLERK"].includes(String(person?.references.role)) || cap==="read" || (audience.kind!=="financial" && cap==="export")) : [];
  function add() {
    if (!audience || !member || !person || changes.length>=100) return;
    if (changes.some(c=>c.domain_kind===audience.kind && c.audience_id===audience.id && c.user_id===member)) {
      setAddError("Für diesen Bereich und dieses Teammitglied ist bereits eine Änderung vorgemerkt.");return;
    }
    if (action==="revoke" && !previous) {setAddError("Es gibt keine bestehende Freigabe zum Widerrufen.");return;}
    if (action==="set" && (!person.references.active || !person.references.role)) {setAddError("Neue Freigaben benötigen ein aktives Teammitglied mit gültiger Mitgliedschaft.");return;}
    const until = expiry ? new Date(expiry) : null;
    if (action==="set" && until && !isFuture(until)) {setAddError("Das Ablaufdatum muss in der Zukunft liegen.");return;}
    setChanges([...changes,{domain_kind:audience.kind,audience_id:audience.id,user_id:member,expected_grant_id:previous?.grant_id ?? null,
      capabilities:action==="revoke" ? [] : caps.filter(c=>choices.includes(c)).sort(),expires_at:action==="revoke" ? null : until?.toISOString() ?? null}]);
    setAddError(null); setError(null);
  }
  async function save() {
    if(inFlight.current || !loaded || !complete || !reviewed || !changes.length)return;
    const body = JSON.stringify({manifest_digest:digest,changes});
    if(request.current?.body!==body)request.current={body,key:crypto.randomUUID()};
    inFlight.current=true;setBusy(true);setError(null);setAddError(null);
    try {setProposal(await api.post<Proposal>(`/api/access-preparation/snapshots/${snapshotId}/grant-proposals`,JSON.parse(body),{headers:{"Idempotency-Key":request.current.key}}));}
    catch(e){setError(e instanceof ApiError && e.status===409 ? "Der Prüfstand ist veraltet oder hat bereits einen Vorschlag. Gespeicherten Vorschlag laden oder einen neuen Prüfstand erfassen." : "Vorschlag nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");}
    finally{inFlight.current=false;setBusy(false);}
  }
  async function accept() {
    if(inFlight.current || !loaded || !proposal || proposal.acceptance || !namesLoaded || !ack)return;
    acceptKey.current ??= crypto.randomUUID();inFlight.current=true;setBusy(true);setError(null);setAddError(null);
    try{
      const receipt=await api.post<Acceptance>(`/api/access-preparation/grant-proposals/${proposal.id}/accept`,{proposal_digest:proposal.proposal_digest,acknowledged:true},{headers:{"Idempotency-Key":acceptKey.current}});
      setProposal({...proposal,acceptance:receipt});
    }catch(e){setError(e instanceof ApiError && e.status===409 ? "Die Berechtigungen oder Prüfdaten haben sich geändert. Neue Freigaben wurden nicht übernommen. Bitte einen neuen Prüfstand erfassen; bei unklarer vorheriger Antwort zuerst den gespeicherten Vorschlag laden." : "Annahme nicht bestätigt. Erneut versuchen; derselbe Auftrag wird wiederverwendet.");}
    finally{inFlight.current=false;setBusy(false);}
  }
  function summary(c:Change) {
    // A saved proposal names ids; the entries of the stand say what they are called, as far as they are loaded.
    const area = areaFor(entries, c);
    const replaced = items.flatMap(item=>item.audience).find(grant=>grant.grant_id===c.expected_grant_id);
    return <><p>{labels[c.domain_kind]} · <BreakableText>{(area && entryName(area,memberName)) || "Eintrag noch nicht geladen"}</BreakableText> · <BreakableText>{memberName(c.user_id)}</BreakableText></p>
      <p>{c.capabilities.length ? `${c.expected_grant_id ? "Ersetzen" : "Neu erteilen"}: ${c.capabilities.map(cap=>labels[cap]).join(", ")}` : "Bestehende Freigabe widerrufen"}</p>
      <p>{c.expires_at ? `Gültig bis ${formatDateTime(c.expires_at)}` : "Ohne Ablaufdatum"}</p>
      {replaced && <p>Bisherige Freigabe: {replaced.capabilities.map(cap=>labels[cap]).join(", ")}</p>}</>;
  }
  return <section className="grid gap-4 [&>*]:!my-0" aria-label="Freigabevorschlag">
    <div className="grid gap-2 [&>*]:!my-0">
      <h3>Konkrete Teamfreigaben vorschlagen</h3>
      <p>Gebäude-, Kontakt- und Finanzdaten haben getrennte Leserkreise. Das Speichern erteilt keine Rechte. Die ausdrückliche Annahme setzt alle vorgeschlagenen Änderungen gemeinsam um.</p>
    </div>
    {loadError && <Notice tone="error" inView={reload > 0}>{loadError}</Notice>}
    <div className="actions">
      <button className="btn" type="button" disabled={busy} onClick={()=>{setLoaded(false);setLoadError(null);setReload(v=>v+1);}}>Gespeicherten Vorschlag laden</button>
    </div>
    {!loaded && !loadError && <ListState flush loading error={null} empty={null} />}
    {proposal ? <>
      <ul className="grid gap-4 [&>*]:!my-0">{proposal.changes.map((c,i)=><li className="card grid gap-2 [&>*]:!my-0" key={i}>{summary(c)}</li>)}</ul>
      {proposal.acceptance ? <Notice tone="success">Annahme gespeichert · {formatDateTime(proposal.acceptance.accepted_at)}. Dieser Beleg dokumentiert die damalige Änderung. Spätere Widerrufe bleiben wirksam. Für die weitere Prüfung einen neuen Prüfstand erfassen.</Notice> : <>
        <label><input type="checkbox" checked={ack} disabled={busy} onChange={e=>setAck(e.target.checked)} /><span>Ich möchte genau diese Teamfreigaben jetzt erteilen, ersetzen oder widerrufen.</span></label>
        {!namesLoaded && <p>Annehmen ist erst möglich, wenn alle Einträge und Teammitglieder mit Namen geladen sind. Bitte laden Sie die restlichen Einträge.</p>}
        <div className="actions">
          <button className="btn" disabled={busy || !loaded || !namesLoaded || !ack} onClick={()=>void accept()}>Freigabevorschlag verbindlich annehmen</button>
        </div>
      </>}
    </> : loaded && <>
      {(!complete || !reviewed) && <p>Alle Einträge laden und den Prüfstand als geprüft vermerken, bevor Änderungen vorgeschlagen werden.</p>}
      <form onSubmit={event => event.preventDefault()}>
      <fieldset disabled={busy || !complete || !reviewed} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
        <label className="select-caption-stack">Datenbereich<Select className="w-full select-tight" value={selected} onChange={e=>{setSelected(e.target.value);setCaps(["read"]);}}><option value="">Bitte auswählen</option>{entries.map(item=><option key={item.id} value={item.id}>{labels[target(item)!.kind]} · {entryName(item,memberName)}</option>)}</Select></label>
        <label className="select-caption-stack">Teammitglied<Select className="w-full select-tight" value={member} onChange={e=>{setMember(e.target.value);setCaps(["read"]);}}><option value="">Bitte auswählen</option>{members.map(item=><option key={item.id} value={item.resource_id}>{memberName(item.resource_id)} · {item.references.role ? roleLabel(String(item.references.role)) : "Ohne Rolle"}{item.references.active ? "" : " · inaktiv"}</option>)}</Select></label>
        <label className="select-caption-stack">Änderung<Select className="w-full select-tight" value={action} onChange={e=>setAction(e.target.value)}><option value="set">Freigabe erteilen oder ersetzen</option><option value="revoke">Freigabe widerrufen</option></Select></label>
        {previous && <p>Bisher gespeichert: {previous.capabilities.map(cap=>labels[cap]).join(", ")}. Bei Ersetzung gelten ausschließlich die neu ausgewählten Rechte.</p>}
        {action==="set" && <><div className="scope-capabilities flex [&>*]:!my-0">{choices.map(cap=><label key={cap}><input type="checkbox" disabled={cap==="read"} checked={caps.includes(cap)} onChange={e=>setCaps(e.target.checked ? [...caps,cap] : caps.filter(c=>c!==cap))} />{labels[cap]}</label>)}</div>
          <label className="select-caption-stack">Ablaufdatum (optional)<DateTimeField value={expiry} onChange={e=>setExpiry(e.target.value)} /></label></>}
        {addError && <Notice tone="error" inView>{addError}</Notice>}
        <div className="actions">
          <button className="btn" type="button" disabled={!audience || !member || changes.length>=100}
            onClick={event => { if (event.currentTarget.form?.reportValidity()) add(); }}>Änderung vormerken</button>
        </div>
        {changes.length > 0 && <ul className="grid gap-4 [&>*]:!my-0">{changes.map((c,i)=><li className="card grid gap-2 [&>*]:!my-0" key={i}>{summary(c)}<div className="actions"><button className="btn" type="button" onClick={()=>setChanges(changes.filter((_,n)=>n!==i))}>Änderung entfernen</button></div></li>)}</ul>}
        <div className="actions">
          <button className="btn" type="button" disabled={!changes.length} onClick={()=>void save()}>Vorschlag zur Prüfung speichern</button>
        </div>
      </fieldset>
      </form>
    </>}
    {error && <Notice tone="error" inView>{error}</Notice>}
  </section>;
}
