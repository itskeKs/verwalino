import { DateTimeField } from "../components/ui/date-field";
import { ListBackLink } from "../components/ListBackLink";
import { useHistoryPagedList } from "../lib/useHistoryPagedList";
import { useListReturnState } from "../lib/listNavigation";
import { formatDateTime } from "../lib/format";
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

interface Domain { id: string; property_id: string; label: string; reason: string; enforcement_status: "PREPARATION" }
interface Grant { id: string; user_display_name: string; capabilities: string[]; reason: string; revoked_at: string | null; expires_at: string | null }
interface Member { id: string; display_name: string; email: string }
const capabilities = { read: "Lesen", prepare: "Bearbeiten", approve: "Freigeben", export: "Exportieren" };

function useRequestKey() {
  const saved = useRef({ body: "", key: "" });
  return {
    headers(body: unknown) {
      const serialized = JSON.stringify(body);
      if (serialized !== saved.current.body) saved.current = { body: serialized, key: crypto.randomUUID() };
      return { "Idempotency-Key": saved.current.key };
    },
    reset() { saved.current = { body: "", key: "" }; },
  };
}

function DomainList() {
  const listReturnState = useListReturnState();
  const page = useHistoryPagedList<Domain>("/api/property-data-domains/page");
  const [property, setProperty] = useState("");
  const [label, setLabel] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Domain | null>(null);
  const key = useRequestKey();
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError(null);
    const body = { property_id: property, label, reason };
    try { setCreated(await api.post<Domain>("/api/property-data-domains", body, { headers: key.headers(body) })); page.reload(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  return <>
    {created ? <Notice tone="success" confirmation onClose={() => setCreated(null)}>Datenbereich vorbereitet: <Link to={`/gebaeudedaten-rechte/${created.id}`}><BreakableText>{created.label}</BreakableText> – Teamfreigaben vorbereiten</Link></Notice> :
      <form className="card grid gap-4 [&>*]:!my-0" onSubmit={submit}>
        <div className="grid gap-2 [&>*]:!my-0"><h2>Datenbereich vorbereiten</h2>
          <p>Jedes Objekt erhält einen gemeinsamen Datenbereich. Die Zuordnung wird dauerhaft festgehalten.</p></div>
        <fieldset disabled={busy} className="form-grid select-caption-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0">
          <PropertySelector value={property} onChange={setProperty} label="Objekt" required emptyLabel="Bitte wählen" />
          <label className="select-caption-stack">Bezeichnung<input required maxLength={255} value={label} onChange={e => setLabel(e.target.value)} /></label>
          <label className="select-caption-stack">Begründung<input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} /></label>
          <div className="actions form-full-width"><button className="btn btn--primary" disabled={!property || busy} type="submit">Datenbereich vorbereiten</button></div>
        </fieldset>
      </form>}
    {error && <Notice tone="error" inView>{error}</Notice>}
    <ListSearch label="Datenbereiche suchen" initialValue={page.query} onSearch={page.setQuery} />
    {page.items.length === 0 && page.error ? <ListState loading={false} error={page.error} retry={page.reload} empty={null} /> : <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 ? <ListState flush loading={page.loading} error={null} empty="Noch keine Datenbereiche vorbereitet." /> : <ul className="grid gap-2 [&>*]:!my-0">
        {page.items.map(domain => <li key={domain.id}><Link to={`/gebaeudedaten-rechte/${domain.id}`} state={listReturnState}><BreakableText>{domain.label}</BreakableText></Link> · Vorbereitet</li>)}
      </ul>}
    </div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

function DomainGrants({ domainId }: { domainId: string }) {
  const [domain, setDomain] = useState<Domain | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [member, setMember] = useState<Member | null>(null);
  const [selected, setSelected] = useState<string[]>(["read"]);
  const [reason, setReason] = useState("");
  const [expiry, setExpiry] = useState("");
  const [busy, setBusy] = useState(false);
  // A refused withdrawal says so in its row: the top of the list is out of sight from the lower rows.
  const [refused, setRefused] = useState<{ id: string; text: string } | null>(null);
  const key = useRequestKey();
  const path = `/api/property-data-domains/${domainId}`;
  const page = usePagedList<Grant>(path + "/grants/page");
  useEffect(() => {
    const controller = new AbortController();
    api.get<Domain>(path, { signal: controller.signal }).then(result => { if (!controller.signal.aborted) setDomain(result); })
      .catch(e => { if (!controller.signal.aborted) setDetailError(errorMessage(e)); });
    return () => controller.abort();
  }, [path]);
  async function submit(event: FormEvent) {
    event.preventDefault(); if (!member) return;
    setBusy(true); setError(null); setRefused(null);
    const body = { user_id: member.id, capabilities: [...selected].sort(), reason, expires_at: expiry ? new Date(expiry).toISOString() : null };
    try { await api.post(path + "/grants", body, { headers: key.headers(body) }); key.reset(); setMember(null); setReason(""); page.reload(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  async function revoke(grant: Grant) {
    setBusy(true); setError(null); setRefused(null);
    try { await api.post(path + `/grants/${grant.id}/revoke`); page.reload(); }
    catch (e) { setRefused({ id: grant.id, text: errorMessage(e) }); } finally { setBusy(false); }
  }
  return <>
    <ListBackLink to="/gebaeudedaten-rechte">Zurück zu den Datenbereichen</ListBackLink>
    {domain && <div className="grid gap-2 [&>*]:!my-0"><h2><BreakableText>{domain.label}</BreakableText></h2><p><BreakableText>{domain.reason}</BreakableText> · <Link to={`/objekte/${domain.property_id}`}>Objekt anzeigen</Link></p></div>}
    {detailError && <Notice tone="error">{detailError}</Notice>}
    <form className="card grid gap-4 [&>*]:!my-0" onSubmit={submit}><h2>Teamfreigabe vorbereiten</h2>
      <fieldset disabled={busy || !domain} className="form-grid select-caption-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0">
        <SearchChoice endpoint="/api/users/page?eligible_for_scope=true" value={member} onChange={setMember} label="Teammitglied" display={item => `${item.display_name} (${item.email})`} required />
        <div className="scope-capabilities flex [&>*]:!my-0">{Object.entries(capabilities).map(([value, caption]) => <label key={value}>
          <input type="checkbox" checked={selected.includes(value)} disabled={value === "read"} onChange={e => setSelected(e.target.checked ? [...selected, value] : selected.filter(item => item !== value))} /> {caption}
        </label>)}</div>
        <label className="select-caption-stack">Begründung<input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} /></label>
        <label className="select-caption-stack">Ablauf (optional, Ortszeit)<DateTimeField value={expiry} onChange={e => setExpiry(e.target.value)} /></label>
        <div className="actions form-full-width"><button className="btn btn--primary" disabled={!member || busy} type="submit">Teamfreigabe vorbereiten</button></div>
      </fieldset>
    </form>
    {error && <Notice tone="error" inView>{error}</Notice>}
    {page.items.length === 0 && page.error ? <ListState loading={false} error={page.error} retry={page.reload} empty={null} /> : <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 ? <ListState flush loading={page.loading} error={null} empty="Noch keine Teamfreigaben vorbereitet." /> : <DataTable wide="xl"><thead><tr><th>Teammitglied</th><th>Rechte</th><th>Begründung</th><th>Status</th><th>Aktion</th></tr></thead><tbody>
      {page.items.map(grant => <tr key={grant.id}><td><BreakableText>{grant.user_display_name}</BreakableText></td><td>{grant.capabilities.map(cap => capabilities[cap as keyof typeof capabilities]).join(", ")}</td><td><BreakableText>{grant.reason}</BreakableText></td>
        <td>{grant.revoked_at ? "Widerrufen" : grant.expires_at ? `Vorbereitet bis ${formatDateTime(grant.expires_at)}` : "Vorbereitet ohne Ablauf"}</td>
        <td data-label="">{refused?.id === grant.id && <div className="pb-2"><Notice tone="error" inView>{refused.text}</Notice></div>}{!grant.revoked_at && <div className="actions"><button className="btn" disabled={busy} onClick={() => void revoke(grant)}>Widerrufen</button></div>}</td></tr>)}
    </tbody></DataTable>}
    </div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

export function PropertyDataDomainsPage() {
  const { session } = useAuth();
  const { domainId } = useParams();
  if (session?.role !== "OWNER_ADMIN") return <AdminOnlyNotice title="Gemeinsame Gebäudedaten" />;
  return <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2">
    <div className="grid gap-2 [&>*]:!my-0"><h1>Gemeinsame Gebäudedaten</h1>
      <p>Diese Freigaben bestimmen bei aktivem Quellschutz den Zugriff auf Gebäudedaten und Quellen. Den aktuellen Zustand und die nächsten Schritte finden Sie unter Berechtigungen.</p>
      <p><Link to="/kontaktdaten-rechte">Kontaktdaten-Rechte vorbereiten</Link></p>
      <p><Link to="/altquellen">Bereits zugeordnete Altquellen prüfen</Link></p>
      <p><Link to="/berechtigungen/pruefungen/quellen">Eigene Originale prüfen und für den Datenbereich freigeben</Link></p>
      <p><Link to="/berechtigungen">Berechtigungen</Link></p>
      <p>Finanzielle Berechtigungen werden separat in den <Link to="/berechtigungen/teamrechte">Abrechnungsbereichen</Link> verwaltet.</p></div>
    {domainId ? <DomainGrants key={domainId} domainId={domainId} /> : <DomainList />}
  </div>;
}
