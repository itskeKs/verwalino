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

type Reason = "CUSTODY_UNVERIFIED" | "EXTERNAL_ORIGINAL_UNAVAILABLE";
interface Disposition { id: string; document_id: string; snapshot_digest: string; reason: Reason; reviewed_by: string; reviewed_at: string }
interface Observation { id: string; document_id: string; snapshot_digest: string; observed_at: string; disposition: Disposition | null }
const reasons: Record<Reason, string> = {
  CUSTODY_UNVERIFIED: "Herkunft weiterhin nicht verifiziert",
  EXTERNAL_ORIGINAL_UNAVAILABLE: "Eigenständig vorliegendes Original nicht verfügbar",
};

function ObservationCard({ row }: { row: Observation }) {
  const [reason, setReason] = useState<Reason>("CUSTODY_UNVERIFIED");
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
    const body = { document_id: row.document_id, snapshot_digest: row.snapshot_digest, reason };
    const fingerprint = JSON.stringify(body);
    if (request.current?.fingerprint !== fingerprint) request.current = { fingerprint, key: crypto.randomUUID() };
    inFlight.current = true; setBusy(true); setError(null);
    try {
      setReceipt(await api.post<Disposition>("/api/mandate-quarantine", body, { headers: { "Idempotency-Key": request.current.key } }));
    } catch (caught) {
      setError(errorMessage(caught));
    } finally { inFlight.current = false; setBusy(false); }
  }
  return <section className="card grid min-w-0 gap-4 [&>*]:!my-0">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Original <BreakableText>{row.document_id}</BreakableText></h2>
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
            <span>Ich bestätige die weitere Quarantäne. Dies erteilt keine Freigabe und bestätigt keine historische Herkunft.</span>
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
  const page = usePagedList<Observation>("/api/mandate-quarantine/page");
  return <div className="grid gap-6 [&>*]:!my-0">
    <header className="grid gap-2 [&>*]:!my-0"><h2>Mandatsquarantäne prüfen</h2><p>Administrative Prüfung unzugeordneter Altunterlagen. Es werden nur Kennungen und Prüfstatus angezeigt.</p></header>
    <p>Die Beobachtung hält den damaligen Metadatenstand fest. Sie belegt weder historische Herkunft noch die Echtheit oder Verfügbarkeit der Datei. Originale bleiben gesperrt und unverändert. Ein Prüfvermerk kann nicht zurückgenommen werden.</p>
    <p>Für die weitere Nutzung laden Sie ein eigenständig vorliegendes Original mit ausdrücklicher Bereichszuordnung beim <Link to="/mandate" className="link">Mandat</Link> hoch.</p>
    {pathname !== "/berechtigungen/pruefungen" && <p><Link className="link" to="/berechtigungen/pruefungen">Offene Prüfungen</Link></p>}
    <p>Die Liste enthält auch bereits geprüfte Einträge.</p>
    {!page.error && !page.loading && <p>Mandatsunterlagen: {page.items.length.toLocaleString("de-DE")} geladen{page.nextCursor ? " · weitere verfügbar" : ""}</p>}
    <div className="actions"><button className="btn" type="button" disabled={page.loading} onClick={() => { page.reload(); setTimeout(() => setAsked(true)); }}>Quarantäne neu laden</button></div>
    {asked && page.error && !page.items.length ? <Notice tone="error" inView>{page.error}</Notice>
      : <ListState flush loading={page.loading} error={page.items.length ? null : page.error} empty={page.items.length === 0 ? "Keine beobachteten Altunterlagen vorhanden. Dies bestätigt keine vollständige Quellenprüfung." : null} />}
    {page.items.length > 0 && <div className="grid gap-4 [&>*]:!my-0">{page.items.map(row => <ObservationCard key={row.id} row={row} />)}</div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </div>;
}

export function MandateQuarantinePage() {
  const { session } = useAuth();
  return session?.role === "OWNER_ADMIN" ? <Inventory key={session.organization_id} /> : <AdminOnlyNotice />;
}
