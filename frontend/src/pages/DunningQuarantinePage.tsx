import { Select } from "../components/ui/select";
import { formatDateTime } from "../lib/format";
import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { MoreResults } from "../components/ListSearch";
import { AdminOnlyNotice } from "../components/AdminOnlyNotice";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";

type Reason = "SOURCE_CONTEXT_UNVERIFIED" | "MIXED_SCOPE_HISTORY";
interface Disposition { id: string; notice_id: string; snapshot_digest: string; reason: Reason; reviewed_by: string; reviewed_at: string }
interface Observation { id: string; notice_id: string; snapshot_digest: string; observed_at: string; disposition: Disposition | null }
const reasons: Record<Reason, string> = {
  SOURCE_CONTEXT_UNVERIFIED: "Abrechnungskontext weiterhin nicht belegt",
  MIXED_SCOPE_HISTORY: "Historie lässt sich keinem eindeutigen Bereich zuordnen",
};

function ObservationCard({ row }: { row: Observation }) {
  const [reason, setReason] = useState<Reason>("SOURCE_CONTEXT_UNVERIFIED");
  const [confirmed, setConfirmed] = useState(false);
  const [savedReceipt, setReceipt] = useState<Disposition | null>(null);
  const receipt = row.disposition ?? savedReceipt;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const request = useRef<{ fingerprint: string; key: string } | null>(null);
  async function review(event: React.FormEvent) {
    event.preventDefault();
    if (inFlight.current || !confirmed || receipt) return;
    const body = { notice_id: row.notice_id, snapshot_digest: row.snapshot_digest, reason };
    const fingerprint = JSON.stringify(body);
    if (request.current?.fingerprint !== fingerprint) request.current = { fingerprint, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); setError(null);
    try {
      setReceipt(await api.post<Disposition>("/api/dunning-quarantine", body, { headers: { "Idempotency-Key": request.current.key } }));
    } catch (caught) {
      setError(errorMessage(caught));
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <section className="card grid min-w-0 gap-4 [&>*]:!my-0">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Mahnung <BreakableText>{row.notice_id}</BreakableText></h2>
      <p>Metadaten beobachtet am {formatDateTime(row.observed_at)}</p>
    </div>
    <details><summary>Prüfkennung anzeigen</summary><code className="block break-all">{row.snapshot_digest}</code></details>
    {receipt ? <Notice tone="success">Quarantäne geprüft · {reasons[receipt.reason]} · {formatDateTime(receipt.reviewed_at)}</Notice>
      : <form onSubmit={event => void review(event)}>
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          <label className="select-caption-stack">Grund für die weitere Quarantäne
            <Select className="w-full select-tight" value={reason} onChange={event => setReason(event.target.value as Reason)}>
              {Object.entries(reasons).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </Select>
          </label>
          <label className="flex items-start gap-2"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
            <span>Ich bestätige die weitere Quarantäne. Dies erteilt keine Freigabe und bestätigt keinen historischen Abrechnungskontext.</span>
          </label>
          <div className="actions"><button className="btn" type="submit" disabled={busy || !confirmed}>Quarantäne als geprüft vermerken</button></div>
        </fieldset>
      </form>}
    {error && <Notice tone="error" inView>{error}</Notice>}
  </section>;
}

function Inventory() {
  const { pathname } = useLocation();
  // The list also loads when the page opens: only a failure the button asked for moves the page. The flag is set one task
  // after the press, when the reload has cleared the old message, so that the press itself does not scroll to it.
  const [asked, setAsked] = useState(false);
  const page = usePagedList<Observation>("/api/dunning-quarantine/page");
  return <div className="grid gap-6 [&>*]:!my-0">
    <header className="grid gap-2 [&>*]:!my-0"><h2>Alte Mahnungen prüfen</h2><p>Administrative Prüfung alter Mahnungen ohne belegten Abrechnungskontext. Es werden nur Kennungen und Prüfstatus angezeigt.</p></header>
    <p>Der Prüfvermerk hält den aktuellen Stand unverändert in Quarantäne. Er ergänzt keinen Abrechnungskontext und kann nicht zurückgenommen werden. Die Mahnung bleibt für die Prüfung bisheriger Mahnstufen und der Aufbewahrung berücksichtigt.</p>
    <p>Neue <Link to="/mahnungen" className="link">Mahnungen</Link> benötigen geprüfte Quellen und einen ausdrücklichen Abrechnungskontext. Eine ungeklärte Historie kann die weitere Erstellung weiterhin blockieren.</p>
    {pathname !== "/berechtigungen/pruefungen" && <p><Link className="link" to="/berechtigungen/pruefungen">Offene Prüfungen</Link></p>}
    <p>Die Liste enthält auch bereits geprüfte Einträge.</p>
    {!page.error && !page.loading && <p>Mahnungen: {page.items.length.toLocaleString("de-DE")} geladen{page.nextCursor ? " · weitere verfügbar" : ""}</p>}
    <div className="actions"><button className="btn" type="button" disabled={page.loading} onClick={() => { page.reload(); setTimeout(() => setAsked(true)); }}>Quarantäne neu laden</button></div>
    {asked && page.error && !page.items.length ? <Notice tone="error" inView>{page.error}</Notice>
      : <ListState flush loading={page.loading} error={page.items.length ? null : page.error} empty={page.items.length === 0 ? "Keine Mahnungen ohne Abrechnungskontext vorhanden. Dies bestätigt keine vollständige Quellenprüfung." : null} />}
    {page.items.length > 0 && <div className="grid gap-4 [&>*]:!my-0">{page.items.map(row => <ObservationCard key={row.id} row={row} />)}</div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </div>;
}

export function DunningQuarantinePage() {
  const { session } = useAuth();
  return session?.role === "OWNER_ADMIN" ? <Inventory key={session.organization_id} /> : <AdminOnlyNotice />;
}
