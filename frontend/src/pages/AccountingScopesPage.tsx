import { DateField, DateTimeField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
import { ListBackLink } from "../components/ListBackLink";
import { useHistoryPagedList } from "../lib/useHistoryPagedList";
import { useListReturnState } from "../lib/listNavigation";
import { formatDate, formatDateTime } from "../lib/format";
import { ScopeControl } from "../components/ScopeControl";
import { ScopePaymentReconciliation } from "../components/ScopePaymentReconciliation";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { PropertySelector } from "../components/PropertySelector";
import { SearchChoice } from "../components/SearchChoice";
import { AdminOnlyNotice } from "../components/AdminOnlyNotice";
import { BreakableText } from "../components/ui/BreakableText";
import { DataTable } from "../components/ui/table";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { managementLabel } from "../lib/domainLabels";

interface Scope { id: string; property_id: string; label: string; scope_type: string; whole_property: boolean; valid_from: string; valid_to: string | null }
interface Grant { id: string; user_id: string; user_display_name: string; capabilities: string[]; reason: string; revoked_at: string | null; expires_at: string | null }
interface User { id: string; display_name: string; email: string }
interface Mandate { id: string; label: string; mandate_type: string }
interface Unit { id: string; number: string }
interface Owner { id: string; display_name: string }
interface Selection { unit: Unit; owner: Owner | null }
const caps = { read: "Lesen", prepare: "Vorbereiten", confirm: "Bestätigen", approve: "Freigeben", send: "Versenden", export: "Exportieren" };

function useCommandKey() {
  const previous = useRef({ payload: "", key: "" });
  const headers = (payload: unknown) => {
    const serialized = JSON.stringify(payload);
    if (serialized !== previous.current.payload) previous.current = { payload: serialized, key: crypto.randomUUID() };
    return { "Idempotency-Key": previous.current.key };
  };
  return { headers, reset: () => { previous.current = { payload: "", key: "" }; } };
}

function UnitSelection({ propertyId, selections, onChange, sev }: {
  propertyId: string; selections: Selection[]; onChange: (items: Selection[]) => void; sev: boolean;
}) {
  const [unit, setUnit] = useState<Unit | null>(null);
  const [owner, setOwner] = useState<Owner | null>(null);
  return <div className="form-full-width grid gap-4 [&>*]:!my-0">
    <SearchChoice endpoint={`/api/units/page?property_id=${propertyId}`} value={unit} onChange={setUnit} label="Einheit" display={item => item.number} />
    {sev && <SearchChoice endpoint="/api/owner-profiles/page" value={owner} onChange={setOwner} label="Geprüfter Eigentümer" display={item => item.display_name} />}
    <div className="actions"><button className="btn" type="button" disabled={!unit || (sev && !owner) || selections.some(s => s.unit.id === unit?.id)} onClick={() => {
      if (unit) { onChange([...selections, { unit, owner: sev ? owner : null }]); setUnit(null); setOwner(null); }
    }}>Einheit aufnehmen</button></div>
    {selections.length > 0 && <ul className="grid gap-2 [&>*]:!my-0">{selections.map(item => <li key={item.unit.id} className="actions"><span><BreakableText>{`${item.unit.number}${item.owner ? ` · ${item.owner.display_name}` : ""}`}</BreakableText></span><button className="btn" type="button" onClick={() => onChange(selections.filter(s => s.unit.id !== item.unit.id))}>Entfernen</button></li>)}</ul>}
  </div>;
}

function CreateScope({ onCreated }: { onCreated: () => void }) {
  const [property, setProperty] = useState("");
  const [kind, setKind] = useState("WEG");
  const [label, setLabel] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [whole, setWhole] = useState(true);
  const [mandate, setMandate] = useState<Mandate | null>(null);
  const [units, setUnits] = useState<Selection[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Scope | null>(null);
  const key = useCommandKey();
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(null);
    const body = { property_id: property, management_mandate_id: mandate?.id ?? null, scope_type: kind, label,
      valid_from: start, valid_to: end || null, whole_property: whole,
      units: whole ? [] : units.map(item => ({ unit_id: item.unit.id, owner_profile_id: item.owner?.id ?? null })) };
    try { setCreated(await api.post<Scope>("/api/accounting-scopes", body, { headers: key.headers(body) })); onCreated(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  if (created) return <Notice tone="success" confirmation onClose={() => setCreated(null)}>Bereich angelegt: <Link to={`/berechtigungen/teamrechte/${created.id}`}><BreakableText>{created.label}</BreakableText> – Teamrechte verwalten</Link></Notice>;
  return <form onSubmit={submit} className="card grid gap-4 [&>*]:!my-0">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Bereich anlegen</h2>
      <p>Objekt, Zeitraum und Einheiten werden verbindlich festgelegt. Teamrechte erteilen Sie anschließend ausdrücklich.</p>
    </div>
    <fieldset className="select-caption-grid form-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0" disabled={busy}>
      <PropertySelector value={property} onChange={id => { setProperty(id); setUnits([]); }} label="Objekt" required emptyLabel="Bitte wählen" />
      <label className="select-caption-stack">Bezeichnung<input required maxLength={255} value={label} onChange={e => setLabel(e.target.value)} /></label>
      <label className="select-caption-stack">Verwaltungsart<Select aria-label="Verwaltungsart" value={kind} onChange={e => { setKind(e.target.value); setUnits([]); if (e.target.value === "SEV") setWhole(false); }}>{["WEG", "MIET", "SEV"].map(value => <option key={value} value={value}>{managementLabel(value)}</option>)}</Select></label>
      <SearchChoice endpoint="/api/mandates/page" value={mandate} onChange={setMandate} label="Mandat (optional)" display={item => `${item.label} (${managementLabel(item.mandate_type)})`} />
      <label className="select-caption-stack">Gültig ab<DateField required value={start} onChange={e => setStart(e.target.value)} /></label>
      <label className="select-caption-stack">Gültig bis (optional)<DateField min={start} value={end} onChange={e => setEnd(e.target.value)} /></label>
      <label className="form-full-width"><input type="checkbox" checked={whole} disabled={kind === "SEV"} onChange={e => { setWhole(e.target.checked); setUnits([]); }} /> Gesamtes Objekt</label>
      {!whole && property && <UnitSelection key={property + kind} propertyId={property} selections={units} onChange={setUnits} sev={kind === "SEV"} />}
      <div className="actions form-full-width"><button className="btn btn--primary" type="submit" disabled={!property || (!whole && !units.length)}>{busy ? "Speichert…" : "Bereich verbindlich anlegen"}</button></div>
    </fieldset>
    {error && <Notice tone="error" inView>{error}</Notice>}
  </form>;
}

function ScopeList() {
  const listReturnState = useListReturnState();
  const page = useHistoryPagedList<Scope>("/api/accounting-scopes/page");
  return <>
    <CreateScope onCreated={page.reload} />
    <ListSearch label="Bereiche suchen" initialValue={page.query} onSearch={page.setQuery} />
    <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 && <ListState flush loading={page.loading && page.items.length === 0} error={page.error} retry={page.reload} empty="Keine Bereiche vorhanden." />}
      {page.items.length > 0 && <DataTable wide="xl"><thead><tr><th>Bereich</th><th>Art</th><th>Gültigkeit</th></tr></thead><tbody>
        {page.items.map(item => <tr key={item.id}><td><Link to={`/berechtigungen/teamrechte/${item.id}`} state={listReturnState}><BreakableText>{item.label}</BreakableText></Link></td><td>{managementLabel(item.scope_type)}</td><td>{formatDate(item.valid_from)} – {item.valid_to ? formatDate(item.valid_to) : "offen"}</td></tr>)}
      </tbody></DataTable>}
    </div>
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

function ScopeGrants({ scopeId }: { scopeId: string }) {
  const [scope, setScope] = useState<Scope | null>(null);
  const [scopeError, setScopeError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api.get<Scope>(`/api/accounting-scopes/${scopeId}`, { signal: controller.signal })
      .then(item => { if (!controller.signal.aborted) setScope(item); })
      .catch(error => { if (!controller.signal.aborted) setScopeError(errorMessage(error)); });
    return () => controller.abort();
  }, [scopeId]);
  const page = usePagedList<Grant>(`/api/accounting-scopes/${scopeId}/grants/page`);
  const [user, setUser] = useState<User | null>(null);
  const [selected, setSelected] = useState<string[]>(["read"]);
  const [reason, setReason] = useState("");
  const [expiry, setExpiry] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A refused withdrawal says so in its row: the top of the list is out of sight from the lower rows.
  const [refused, setRefused] = useState<{ id: string; text: string } | null>(null);
  const key = useCommandKey();
  async function submit(event: FormEvent) {
    event.preventDefault(); if (!user) return; setBusy(true); setError(null); setRefused(null);
    const body = { user_id: user.id, capabilities: [...selected].sort(), reason, expires_at: expiry ? new Date(expiry).toISOString() : null };
    try { await api.post(`/api/accounting-scopes/${scopeId}/grants`, body, { headers: key.headers(body) }); page.reload(); key.reset(); setUser(null); setReason(""); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  async function revoke(grant: Grant) {
    setBusy(true); setError(null); setRefused(null);
    try { await api.post(`/api/accounting-scopes/${scopeId}/grants/${grant.id}/revoke`); page.reload(); }
    catch (e) { setRefused({ id: grant.id, text: errorMessage(e) }); } finally { setBusy(false); }
  }
  return <>
    <ListBackLink to="/berechtigungen/teamrechte">Alle Teamrechte</ListBackLink>
    {scope && <div className="grid gap-2 [&>*]:!my-0"><h2><BreakableText>{scope.label}</BreakableText> ({managementLabel(scope.scope_type)})</h2><p>Gültig {formatDate(scope.valid_from)} bis {scope.valid_to ? formatDate(scope.valid_to) : "offen"} · <Link to={`/objekte/${scope.property_id}`}>Objekt anzeigen</Link></p></div>}
    {scopeError && <Notice tone="error">{scopeError}</Notice>}
    <form className="card grid gap-4 [&>*]:!my-0" onSubmit={submit}><h2>Teamfreigabe erteilen</h2>
      <fieldset className="form-grid select-caption-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0" disabled={busy || !scope}>
        <SearchChoice endpoint="/api/users/page?eligible_for_scope=true" value={user} onChange={setUser} label="Teammitglied" display={item => `${item.display_name} (${item.email})`} required />
        <div className="scope-capabilities flex [&>*]:!my-0">{Object.entries(caps).map(([value, caption]) => <label key={value}><input type="checkbox" checked={selected.includes(value)} disabled={value === "read"} onChange={e => setSelected(e.target.checked ? [...selected, value] : selected.filter(item => item !== value))} /> {caption}</label>)}</div>
        <label className="select-caption-stack">Begründung<input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} /></label>
        <label className="select-caption-stack">Ablauf (optional, Ortszeit)<DateTimeField value={expiry} onChange={e => setExpiry(e.target.value)} /></label>
        <div className="actions form-full-width"><button className="btn btn--primary" type="submit">Freigabe erteilen</button></div>
      </fieldset>
    </form>
    {(error || (!page.items.length && page.error)) && <Notice tone="error" inView={!!error}>{error || page.error}</Notice>}
    <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 && !page.error ? <ListState flush loading={page.loading} error={null} empty="Noch keine Teamfreigaben erteilt." /> : page.items.length > 0 && <DataTable wide="xl"><thead><tr><th>Teammitglied</th><th>Rechte</th><th>Begründung</th><th>Status</th><th>Aktion</th></tr></thead><tbody>
        {page.items.map(grant => <tr key={grant.id}><td><BreakableText>{grant.user_display_name}</BreakableText></td><td>{grant.capabilities.map(value => caps[value as keyof typeof caps]).join(", ")}</td><td><BreakableText>{grant.reason}</BreakableText></td><td>{grant.revoked_at ? "Widerrufen" : grant.expires_at ? `Erteilt bis ${formatDateTime(grant.expires_at)}` : "Erteilt ohne Ablauf"}</td><td data-label="">{refused?.id === grant.id && <div className="pb-2"><Notice tone="error" inView>{refused.text}</Notice></div>}{!grant.revoked_at && <div className="actions"><button className="btn" disabled={busy} onClick={() => void revoke(grant)}>Widerrufen</button></div>}</td></tr>)}
      </tbody></DataTable>}
    </div>
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
    {scope && <ScopePaymentReconciliation scopeId={scopeId} />}
  </>;
}

export function AccountingScopesPage() {
  const { session } = useAuth();
  const { scopeId } = useParams();
  if (session?.role !== "OWNER_ADMIN") return <AdminOnlyNotice />;
  return <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2">
    <div className="grid gap-2 [&>*]:!my-0"><h2>Teamrechte</h2>
      <p>Erteilen Sie Teamrechte ausdrücklich je Abrechnungskreis. Für Objektdaten und Quellen prüfen Sie zusätzlich die Gebäudedaten-Rechte. SEV-Bereiche können vorbereitet, Finanzdaten dort noch nicht zugeordnet werden.</p></div>
    <ScopeControl />
    {scopeId ? <ScopeGrants key={scopeId} scopeId={scopeId} /> : <ScopeList />}
  </div>;
}
