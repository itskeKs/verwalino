import { DateTimeField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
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
import { SearchChoice } from "../components/SearchChoice";
import { AdminOnlyNotice } from "../components/AdminOnlyNotice";
import { BreakableText } from "../components/ui/BreakableText";
import { DataTable } from "../components/ui/table";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";

interface Domain { id: string; person_id: string; label: string; reason_code: ReasonCode; enforcement_status: "PREPARATION" }
interface Grant { id: string; user_display_name: string; capabilities: string[]; reason_code: ReasonCode; revoked_at: string | null; expires_at: string | null }
type ReasonCode = "INITIAL_SETUP" | "TEAM_ACCESS" | "TEMPORARY_ACCESS" | "REPLACEMENT";
const reasons: Record<ReasonCode, string> = { INITIAL_SETUP: "Ersteinrichtung", TEAM_ACCESS: "Teamzugriff", TEMPORARY_ACCESS: "Befristeter Zugriff", REPLACEMENT: "Ersatz einer Freigabe" };
interface Contact { id: string; first_name: string; last_name: string }
function ReasonChoice({ value, onChange }: { value: ReasonCode; onChange: (value: ReasonCode) => void }) {
  return <label className="select-caption-stack">Begründung<Select value={value} onChange={e => onChange(e.target.value as ReasonCode)}>{Object.entries(reasons).map(([code, label]) => <option key={code} value={code}>{label}</option>)}</Select></label>;
}

interface Member { id: string; display_name: string; email: string }
const capabilities = { read: "Lesen", prepare: "Bearbeiten", export: "Exportieren" };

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
  const page = useHistoryPagedList<Domain>("/api/person-data-domains/page");
  const [person, setPerson] = useState<Contact | null>(null);
  const [reason, setReason] = useState<ReasonCode>("INITIAL_SETUP");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<Domain | null>(null);
  const key = useRequestKey();
  async function submit(event: FormEvent) {
    event.preventDefault(); if (!person) return; setBusy(true); setError(null);
    const body = { person_id: person.id, reason_code: reason };
    try { setCreated(await api.post<Domain>("/api/person-data-domains", body, { headers: key.headers(body) })); page.reload(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  return <>
    {created ? <Notice tone="success" confirmation onClose={() => setCreated(null)}>Datenbereich vorbereitet: <Link to={`/kontaktdaten-rechte/${created.id}`}><BreakableText>{created.label}</BreakableText> – Teamfreigaben vorbereiten</Link></Notice> :
      <form className="card grid gap-4 [&>*]:!my-0" onSubmit={submit}>
        <div className="grid gap-2 [&>*]:!my-0"><h2>Datenbereich vorbereiten</h2>
          <p>Jeder Kontakt erhält einen eigenen Datenbereich. Die Zuordnung wird dauerhaft festgehalten; die Kennung enthält keinen Kontaktnamen.</p></div>
        <fieldset disabled={busy} className="form-grid select-caption-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0">
          <SearchChoice endpoint="/api/persons/page" value={person} onChange={setPerson} label="Kontakt" display={item => `${item.first_name} ${item.last_name}`} required />
          <ReasonChoice value={reason} onChange={setReason} />
          <div className="actions form-full-width"><button className="btn btn--primary" disabled={!person || busy} type="submit">Datenbereich vorbereiten</button></div>
        </fieldset>
      </form>}
    {error && <Notice tone="error" inView>{error}</Notice>}
    <ListSearch label="Datenbereiche suchen" initialValue={page.query} onSearch={page.setQuery} />
    {page.items.length === 0 && page.error ? <ListState loading={false} error={page.error} retry={page.reload} empty={null} /> : <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 ? <ListState flush loading={page.loading} error={null} empty="Noch keine Datenbereiche vorbereitet." /> : <ul className="grid gap-2 [&>*]:!my-0">
        {page.items.map(domain => <li key={domain.id}><Link to={`/kontaktdaten-rechte/${domain.id}`} state={listReturnState}><BreakableText>{domain.label}</BreakableText></Link> · Vorbereitet</li>)}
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
  const [reason, setReason] = useState<ReasonCode>("TEAM_ACCESS");
  const [expiry, setExpiry] = useState("");
  const [busy, setBusy] = useState(false);
  // A refused withdrawal says so in its row: the top of the list is out of sight from the lower rows.
  const [refused, setRefused] = useState<{ id: string; text: string } | null>(null);
  const key = useRequestKey();
  const path = `/api/person-data-domains/${domainId}`;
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
    const body = { user_id: member.id, capabilities: [...selected].sort(), reason_code: reason, expires_at: expiry ? new Date(expiry).toISOString() : null };
    try { await api.post(path + "/grants", body, { headers: key.headers(body) }); key.reset(); setMember(null); setReason("TEAM_ACCESS"); page.reload(); }
    catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  async function revoke(grant: Grant) {
    setBusy(true); setError(null); setRefused(null);
    try { await api.post(path + `/grants/${grant.id}/revoke`); page.reload(); }
    catch (e) { setRefused({ id: grant.id, text: errorMessage(e) }); } finally { setBusy(false); }
  }
  return <>
    <ListBackLink to="/kontaktdaten-rechte">Zurück zu den Datenbereichen</ListBackLink>
    {domain && <div className="grid gap-2 [&>*]:!my-0"><h2><BreakableText>{domain.label}</BreakableText></h2><p>{reasons[domain.reason_code]} · <Link to={`/personen/${domain.person_id}`}>Kontakt anzeigen</Link></p></div>}
    {detailError && <Notice tone="error">{detailError}</Notice>}
    <form className="card grid gap-4 [&>*]:!my-0" onSubmit={submit}><h2>Teamfreigabe vorbereiten</h2>
      <fieldset disabled={busy || !domain} className="form-grid select-caption-grid m-0 min-w-0 border-0 p-0 [&>*]:!my-0">
        <SearchChoice endpoint="/api/users/page?eligible_for_scope=true" value={member} onChange={setMember} label="Teammitglied" display={item => `${item.display_name} (${item.email})`} required />
        <div className="scope-capabilities flex [&>*]:!my-0">{Object.entries(capabilities).map(([value, caption]) => <label key={value}>
          <input type="checkbox" checked={selected.includes(value)} disabled={value === "read"} onChange={e => setSelected(e.target.checked ? [...selected, value] : selected.filter(item => item !== value))} /> {caption}
        </label>)}</div>
        <ReasonChoice value={reason} onChange={setReason} />
        <label className="select-caption-stack">Ablauf (optional, Ortszeit)<DateTimeField value={expiry} onChange={e => setExpiry(e.target.value)} /></label>
        <div className="actions form-full-width"><button className="btn btn--primary" disabled={!member || busy} type="submit">Teamfreigabe vorbereiten</button></div>
      </fieldset>
    </form>
    {error && <Notice tone="error" inView>{error}</Notice>}
    {page.items.length === 0 && page.error ? <ListState loading={false} error={page.error} retry={page.reload} empty={null} /> : <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 ? <ListState flush loading={page.loading} error={null} empty="Noch keine Teamfreigaben vorbereitet." /> : <DataTable wide="xl"><thead><tr><th>Teammitglied</th><th>Rechte</th><th>Begründung</th><th>Status</th><th>Aktion</th></tr></thead><tbody>
      {page.items.map(grant => <tr key={grant.id}><td><BreakableText>{grant.user_display_name}</BreakableText></td><td>{grant.capabilities.map(cap => capabilities[cap as keyof typeof capabilities]).join(", ")}</td><td>{reasons[grant.reason_code]}</td>
        <td>{grant.revoked_at ? "Widerrufen" : grant.expires_at ? `Vorbereitet bis ${formatDateTime(grant.expires_at)}` : "Vorbereitet ohne Ablauf"}</td>
        <td data-label="">{refused?.id === grant.id && <div className="pb-2"><Notice tone="error" inView>{refused.text}</Notice></div>}{!grant.revoked_at && <div className="actions"><button className="btn" disabled={busy} onClick={() => void revoke(grant)}>Widerrufen</button></div>}</td></tr>)}
    </tbody></DataTable>}
    </div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

export function PersonDataDomainsPage() {
  const { session } = useAuth();
  const { domainId } = useParams();
  if (session?.role !== "OWNER_ADMIN") return <AdminOnlyNotice title="Kontaktdaten-Rechte" />;
  return <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2">
    <div className="grid gap-2 [&>*]:!my-0"><h1>Kontaktdaten-Rechte</h1>
      <p>Diese Freigaben bestimmen bei aktivem Quellschutz den gemeinsamen Zugriff auf Kontaktdaten. Den aktuellen Zustand und die nächsten Schritte finden Sie unter Berechtigungen.</p>
      <p>Objektfreigaben und Verwaltungsrollen gewähren keine automatische Kontaktfreigabe.</p>
      <p><Link to="/berechtigungen">Berechtigungen</Link></p>
      <p>Finanzielle Berechtigungen werden separat in den <Link to="/berechtigungen/teamrechte">Abrechnungsbereichen</Link> verwaltet.</p></div>
    {domainId ? <DomainGrants key={domainId} domainId={domainId} /> : <DomainList />}
  </div>;
}
