import { formatDateTime } from "../lib/format";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";

import { sourceAdmissionReviewApi } from "../api/endpoints";
import type { SourceAdmissionReviewCommand as ReviewCommand, PendingSourceAdmissionReview as PendingSource, SourceAdmissionReviewReceipt as Receipt } from "../api/types";
const endpoint = sourceAdmissionReviewApi.base;

function ReviewReceipt({ receipt }: { receipt: Receipt }) {
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Freigabenachweis">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Quellenfreigabe dokumentiert</h2>
      <p>Freigegeben am {formatDateTime(receipt.created_at)} · Revision {receipt.draft_revision}</p>
      <p className="whitespace-pre-wrap"><BreakableText>{receipt.reason}</BreakableText></p>
      <p><Link to={`/objekte/${receipt.property_id}`}>Zielobjekt anzeigen</Link> · <Link to={`/berechtigungen/pruefungen/quellen/${receipt.id}`}>Freigabenachweis öffnen</Link></p>
    </div>
    <details><summary>Original identifizieren</summary><div className="grid gap-2 [&>*]:!my-0"><p>SHA-256: <BreakableText>{receipt.content_sha256}</BreakableText></p><p>Dokument: <BreakableText>{receipt.document_id}</BreakableText></p></div></details>
  </section>;
}

function ReviewForm({ source }: { source: PendingSource }) {
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [submitted, setSubmitted] = useState(false);
  const command = useRef<{ body: ReviewCommand; key: string } | null>(null);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !confirmed || !reason.trim()) return;
    command.current ??= { key: crypto.randomUUID(), body: { document_id: source.document_id, import_id: source.import_id,
      draft_revision: source.draft_revision, content_sha256: source.content_sha256, reason: reason.trim() } };
    setSubmitted(true); setBusy(true); setError(null);
    try { setReceipt(await sourceAdmissionReviewApi.review(command.current.body, command.current.key)); }
    catch (e) {
      setError(e instanceof ApiError && e.status === 404 ? "Die Quelle ist mit Ihren aktuellen Rechten nicht mehr verfügbar." :
        e instanceof ApiError && e.status === 409 ? "Der Prüfstand hat sich geändert oder die Quelle ist bereits freigegeben. Bitte die Liste neu laden und erneut prüfen." :
          "Keine bestätigte Antwort erhalten. Wiederholen Sie denselben Auftrag; Ihre Angaben bleiben erhalten.");
    } finally { setBusy(false); }
  }
  if (receipt) return <ReviewReceipt receipt={receipt} />;
  return <form className="card grid min-w-0 gap-4 [&>*]:!my-0" onSubmit={submit}>
    <div className="grid gap-2 [&>*]:!my-0">
      <h2><BreakableText>{source.title}</BreakableText></h2>
      <p>Zielobjekt: <Link to={`/objekte/${source.property_id}`}><BreakableText>{source.property_name}</BreakableText></Link> · Revision {source.draft_revision}</p>
      {source.can_preview ? <p><a href={`${endpoint}/originals/${source.document_id}/content`} target="_blank" rel="noreferrer">Original prüfen: <BreakableText>{source.original_filename}</BreakableText></a></p> : <p>Die Originaldatei ist mit Ihren aktuellen Rechten nicht zugänglich.</p>}
    </div>
    <details><summary>Original identifizieren</summary><p>SHA-256: <BreakableText>{source.content_sha256}</BreakableText></p></details>
    <label className="select-caption-stack">Begründung der Quellenfreigabe
      <textarea id={`reason-${source.id}`} className="w-full" required maxLength={2000} rows={3} value={reason} disabled={busy || submitted} onChange={e => setReason(e.target.value)} /></label>
    <label className="choice-hang"><input type="checkbox" checked={confirmed} disabled={busy || submitted} onChange={e => setConfirmed(e.target.checked)} />
      Ich habe Original und Zielobjekt geprüft und gebe diese Quelle für den vorbereiteten Datenbereich des Objekts frei.</label>
    {error && <Notice tone="error" inView>{error}</Notice>}
    <div className="actions"><button className="btn btn--primary" disabled={busy || !confirmed || !reason.trim()} type="submit">{busy ? "Speichere…" : submitted ? "Denselben Auftrag wiederholen" : "Quelle freigeben"}</button></div>
  </form>;
}

function PendingReviews() {
  const { session } = useAuth();
  const { pathname } = useLocation();
  const page = usePagedList<PendingSource>(endpoint + "/pending/page");
  const [generation, setGeneration] = useState(0);
  // The list also loads when the page opens: only a failure the button asked for moves the page. The flag is set one task
  // after the press, when the reload has cleared the old message, so that the press itself does not scroll to it.
  const [asked, setAsked] = useState(false);
  function refresh() { setGeneration(value => value + 1); page.reload(); setTimeout(() => setAsked(true)); }
  return <>
    <p>Hier erscheinen eigene Originale, die Sie mit Ihren aktuellen Rechten für das Zielobjekt prüfen und freigeben können.</p>
    {session?.role === "OWNER_ADMIN" && pathname !== "/berechtigungen/pruefungen" &&
      <p><Link className="link" to="/berechtigungen/pruefungen">Offene Prüfungen</Link></p>}
    {!page.error && !page.loading && <p>Quellenfreigaben: {page.items.length.toLocaleString("de-DE")} geladen{page.nextCursor ? " · weitere verfügbar" : ""}</p>}
    <ListSearch label="Originale suchen" onSearch={page.setQuery} />
    <div className="actions"><button className="btn" disabled={page.loading} onClick={refresh}>Liste neu laden</button></div>
    {asked && page.error && !page.items.length ? <Notice tone="error" inView>{page.error}</Notice>
      : <ListState flush loading={page.loading} error={page.items.length ? null : page.error} empty={page.items.length ? null : "Keine offenen Quellenfreigaben verfügbar."} />}
    {page.items.length > 0 && <div className="grid gap-4 [&>*]:!my-0">{page.items.map(source => <ReviewForm key={`${generation}:${source.id}`} source={source} />)}</div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
  </>;
}

function ReceiptDetail({ reviewId }: { reviewId: string }) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    sourceAdmissionReviewApi.get(reviewId, controller.signal).then(value => { if (!controller.signal.aborted) setReceipt(value); })
      .catch(() => { if (!controller.signal.aborted) setError("Freigabenachweis mit Ihren aktuellen Rechten nicht verfügbar."); });
    return () => controller.abort();
  }, [reviewId]);
  return <>{error ? <Notice tone="error">{error}</Notice> : receipt ? <ReviewReceipt receipt={receipt} /> : <ListState flush loading error={null} empty={null} />}</>;
}

export function SourceAdmissionReviewsPage() {
  const { reviewId } = useParams();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  return <div className="paged-list source-admission-review grid min-w-0 gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2"><div className="grid gap-2 [&>*]:!my-0"><h2>Quellenfreigaben</h2>
    <p>Die Freigabe dokumentiert Ihre heutige Entscheidung für den Datenbereich des Zielobjekts. Bei aktivem Quellschutz benötigen Mitarbeitende zusätzlich ihre aktuellen Gebäudedaten-Rechte.</p></div>
    {reviewId ? <><p><Link className="link" to="/berechtigungen/pruefungen/quellen">Zur Liste der Quellenfreigaben</Link></p><ReceiptDetail key={reviewId} reviewId={reviewId} /></> :
      canWrite ? <PendingReviews /> : <Notice tone="warning">Quellenfreigaben erfordern Schreibrechte.</Notice>}
  </div>;
}
