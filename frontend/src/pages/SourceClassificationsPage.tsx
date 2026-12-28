import { Select } from "../components/ui/select";
import { countOf, formatDateTime } from "../lib/format";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { SourceSecurityNotice } from "../components/SourceSecurityNotice";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";

import { sourceClassificationApi } from "../api/endpoints";
import type { SourceClassificationCommand as ReviewCommand, PendingSourceClassification as PendingSource, SourceClassificationReceipt as Receipt } from "../api/types";
const endpoint = sourceClassificationApi.base;

function ReviewReceipt({ receipt }: { receipt: Receipt }) {
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Prüfnachweis">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Altquelle eingestuft</h2>
      <p>{receipt.decision === "ADMITTED" ? "Für die spätere Aktivierung freigegeben" : "Für die spätere Aktivierung gesperrt"} · {formatDateTime(receipt.created_at)}</p>
      <p className="whitespace-pre-wrap"><BreakableText>{receipt.reason}</BreakableText></p>
      <p><Link to={`/objekte/${receipt.property_id}`}>Zielobjekt anzeigen</Link> · <Link to={`/altquellen/${receipt.id}`}>Prüfnachweis öffnen</Link></p>
    </div>
    <details><summary>Original identifizieren</summary><div className="grid gap-2 [&>*]:!my-0"><p>SHA-256: <BreakableText>{receipt.content_sha256}</BreakableText></p><p>Dokument: <BreakableText>{receipt.document_id}</BreakableText></p></div></details>
  </section>;
}

function ReviewForm({ source }: { source: PendingSource }) {
  const [decision, setDecision] = useState<ReviewCommand["decision"]>(source.can_admit ? "ADMITTED" : "QUARANTINED");
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const command = useRef<{ body: ReviewCommand; key: string } | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !confirmed || !reason.trim() || !source.quiescent || (decision === "ADMITTED" && !source.can_admit)) return;
    command.current ??= { key: crypto.randomUUID(), body: { document_id: source.document_id, property_id: source.property_id,
      source_context_digest: source.source_context_digest, content_sha256: source.content_sha256, decision, reason: reason.trim() } };
    setSubmitted(true); setBusy(true); setError(null);
    try { setReceipt(await sourceClassificationApi.classify(command.current.body, command.current.key)); }
    catch (e) {
      setError(e instanceof ApiError && e.status === 404 ? "Die Quelle ist mit Ihren aktuellen Rechten nicht mehr verfügbar." :
        e instanceof ApiError && e.status === 409 ? "Der Prüfstand hat sich geändert oder die Quelle ist bereits eingestuft. Bitte die Liste neu laden und erneut prüfen." :
          "Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Auftrag; Ihre Angaben bleiben erhalten.");
    } finally { setBusy(false); }
  }
  if (receipt) return <ReviewReceipt receipt={receipt} />;
  return <form className="card grid min-w-0 gap-4 [&>*]:!my-0" onSubmit={submit}>
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Original {source.document_id.slice(0, 8)}</h2>
      <p>Zielobjekt: <Link to={`/objekte/${source.property_id}`}><BreakableText>{source.property_name}</BreakableText></Link> · {countOf(source.linked_import_count, 'Importverknüpfung', 'Importverknüpfungen')}</p>
      {source.can_preview ? <p><a href={`${endpoint}/originals/${source.document_id}/content`} target="_blank" rel="noreferrer">Eigenes Original prüfen</a></p> : <p>Die Originaldatei ist für diese Prüfung nicht zugänglich.</p>}
      {!source.can_admit && <p>Die Quelle kann nicht freigegeben werden. Sie können sie für die spätere Aktivierung sperren, ohne ihre Herkunft umzuschreiben.</p>}
    </div>
    {!source.quiescent && <Notice tone="info">Am verknüpften Import wird noch gearbeitet. Bitte nach Abschluss neu laden.</Notice>}
    <div className="select-caption-stack"><label htmlFor={`decision-${source.id}`}>Entscheidung für die spätere Aktivierung</label>
    <Select id={`decision-${source.id}`} value={decision} disabled={busy || submitted || !source.quiescent} onChange={e => { setDecision(e.target.value as ReviewCommand["decision"]); setConfirmed(false); }}>
      <option value="ADMITTED" disabled={!source.can_admit}>Quelle freigeben</option>
      <option value="QUARANTINED">Quelle sperren</option>
    </Select></div>
    <details><summary>Original identifizieren</summary><p>SHA-256: <BreakableText>{source.content_sha256}</BreakableText></p></details>
    <label className="select-caption-stack">Begründung der Einstufung
      <textarea id={`reason-${source.id}`} className="w-full" required maxLength={2000} rows={3} value={reason} disabled={busy || submitted} onChange={e => setReason(e.target.value)} /></label>
    <label className="choice-hang"><input type="checkbox" checked={confirmed} disabled={busy || submitted} onChange={e => setConfirmed(e.target.checked)} />
      {decision === "ADMITTED" ? "Ich habe mein Original und das Zielobjekt geprüft und bestätige die Freigabe für die spätere Aktivierung." : "Ich bestätige die Sperre dieser Quelle für die spätere Aktivierung. Ihre Herkunft bleibt unverändert."}</label>
    {error && <Notice tone="error" inView>{error}</Notice>}
    <div className="actions"><button className="btn btn--primary" disabled={busy || !confirmed || !reason.trim() || !source.quiescent} type="submit">{busy ? "Speichere…" : submitted ? "Denselben Auftrag wiederholen" : "Einstufung speichern"}</button></div>
  </form>;
}

function PendingReviews() {
  const page = usePagedList<PendingSource>(endpoint + "/pending/page");
  const [generation, setGeneration] = useState(0);
  // The list also loads when the page opens: only a failure the button asked for moves the page. The flag is set one task
  // after the press, when the reload has cleared the old message, so that the press itself does not scroll to it.
  const [asked, setAsked] = useState(false);
  function refresh() { setGeneration(value => value + 1); page.reload(); setTimeout(() => setAsked(true)); }
  return <>
    <p>Hier erscheinen bereits zugeordnete Originale in den Datenbereichen, für die Sie ausdrückliche Prüf- und Freigaberechte haben.</p>
    <ListSearch label="Nach Dokument-ID suchen" onSearch={page.setQuery} />
    <div className="actions"><button className="btn" disabled={page.loading} onClick={refresh}>Liste neu laden</button></div>
    {asked && page.error && !page.items.length ? <Notice tone="error" inView>{page.error}</Notice>
      : <ListState flush loading={page.loading} error={page.items.length ? null : page.error} empty={page.items.length ? null : "Keine offenen Altquellen verfügbar."} />}
    {page.items.length > 0 && <div className="grid gap-4 [&>*]:!my-0">{page.items.map(source => <ReviewForm key={`${generation}:${source.id}`} source={source} />)}</div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

function ReceiptDetail({ reviewId }: { reviewId: string }) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    sourceClassificationApi.get(reviewId, controller.signal).then(value => { if (!controller.signal.aborted) setReceipt(value); })
      .catch(() => { if (!controller.signal.aborted) setError("Prüfnachweis mit Ihren aktuellen Rechten nicht verfügbar."); });
    return () => controller.abort();
  }, [reviewId]);
  return <>{error ? <Notice tone="error">{error}</Notice> : receipt ? <ReviewReceipt receipt={receipt} /> : <ListState flush loading error={null} empty={null} />}</>;
}

export function SourceClassificationsPage() {
  const { reviewId } = useParams();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN";
  return <div className="paged-list source-admission-review grid min-w-0 gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2"><div className="grid gap-2 [&>*]:!my-0"><h1>Altquellen prüfen</h1>
    <p>Hier dokumentieren Sie die Freigabe oder Sperre von Altquellen. Unklare Herkunft wird nicht nachträglich ergänzt.</p></div>
    {canWrite && <SourceSecurityNotice key={session.organization_id} />}
    {reviewId ? <><p><Link to="/altquellen">Zur Liste der Altquellen</Link></p><ReceiptDetail key={reviewId} reviewId={reviewId} /></> :
      canWrite ? <PendingReviews /> : <Notice tone="warning">Die Einstufung erfordert Administratorrechte und ausdrückliche Rechte am Datenbereich.</Notice>}
  </div>;
}
