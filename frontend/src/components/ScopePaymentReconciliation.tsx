import { useRef, useState } from "react";
import { api, errorMessage } from "../api/client";
import { usePagedList } from "../hooks/usePagedList";
import { centsFromDecimal, countOf, formatDate, formatMoney } from "../lib/format";
import { MoreResults } from "./ListSearch";
import { BreakableText } from "./ui/BreakableText";
import { DataTable } from "./ui/table";
import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";

interface Candidate {
  id: string; bank_label: string; value_date: string; direction: string; amount: string;
  payment_type: string; proof_status: "proven" | "review_required"; blocker: string | null; source_digest: string | null;
}
const blockers: Record<string, string> = {
  scope_units_not_supported: "Einheitenzuordnung muss einzeln geprüft werden",
  payment_not_booked: "Noch nicht gebucht",
  already_classified: "Bereits zugeordnet – Vorschau neu laden",
  unproven_settlement_source: "Zugehörige Abrechnung noch nicht eindeutig zugeordnet",
  conflicting_correction_account: "Stornokette passt nicht zum Konto",
  binding_semantics_conflict: "Zeitraum, Mandat oder Zahlungstyp passen nicht zum Kreis",
  not_available: "Datensatz nicht verfügbar",
};

function PaymentReview({ scopeId }: { scopeId: string }) {
  const endpoint = `/api/accounting-scopes/${scopeId}/legacy-payments`;
  const page = usePagedList<Candidate>(endpoint);
  const [selected, setSelected] = useState<Candidate[]>([]);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<number | null>(null);
  const replay = useRef({ body: "", key: "" });
  function reload() { setSelected([]); setError(null); setResult(null); page.reload(); }
  async function apply(event: React.FormEvent) {
    event.preventDefault();
    if (!selected.length || selected.length > 200 || page.error || page.loading || busy) return;
    const body = { reason: reason.trim(), items: selected.map(item => ({ payment_id: item.id, source_digest: item.source_digest })).sort((a, b) => a.payment_id.localeCompare(b.payment_id)) };
    const serialized = JSON.stringify(body);
    if (replay.current.body !== serialized) replay.current = { body: serialized, key: crypto.randomUUID() };
    setBusy(true); setError(null); setResult(null);
    try {
      const response = await api.post<{ items: unknown[] }>(endpoint, body, { headers: { "Idempotency-Key": replay.current.key } });
      setSelected([]); setResult(response.items.length); page.reload();
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  }
  return <form onSubmit={apply} className="grid gap-4 [&>*]:!my-0">
    <p>Die Vorschau prüft gebuchte Altzahlungen anhand ihres bereits zugeordneten Kontos. Eine Übernahme ergänzt die belegte Kreiszuordnung und erhält die ursprüngliche Buchung.</p>
    <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
      <div className="actions">
        <button type="button" className="btn" onClick={reload}>Vorschau neu laden</button>
      </div>
      {page.error && !page.items.length && <Notice tone="error">Vorschau nicht verfügbar: {page.error}</Notice>}
      {page.items.length > 0 && <DataTable wide="xl"><thead><tr><th>Auswahl</th><th>Konto / Datum</th><th>Betrag</th><th>Prüfung</th></tr></thead><tbody>
        {page.items.map(item => {
          const checked = selected.some(row => row.id === item.id);
          return <tr key={item.id}><td><label className="choice-cell"><input type="checkbox" aria-label={`Zahlung ${item.bank_label} ${item.value_date} auswählen`}
            checked={checked} disabled={item.proof_status !== "proven" || !item.source_digest || (!checked && selected.length >= 200)}
            onChange={e => { setResult(null); setSelected(e.target.checked ? [...selected, item] : selected.filter(row => row.id !== item.id)); }} /></label></td>
            <td><BreakableText>{item.bank_label}</BreakableText><br />{formatDate(item.value_date)}</td><td className="numeric"><span className="amount">{item.direction === "OUT" ? "−" : "+"}{formatMoney(centsFromDecimal(item.amount))}</span></td>
            <td>{item.proof_status === "proven" ? "Durch Konto belegt" : blockers[item.blocker ?? ""] ?? "Einzelprüfung erforderlich"}</td></tr>;
        })}
      </tbody></DataTable>}
      <ListState flush loading={page.loading} error={null} empty={!page.error && !page.items.length ? "Keine weiteren Altzahlungen auf den zugeordneten Konten gefunden." : null} />
      <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length && page.error ? `Vorschau nicht verfügbar: ${page.error}` : null} />
      <p>{countOf(selected.length, "Zahlung", "Zahlungen")} ausgewählt (höchstens 200 je Übernahme).</p>
      <label className="select-caption-stack">Begründung der Übernahme<input required maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} /></label>
      <div className="actions">
        <button type="submit" className="btn btn--primary" disabled={!selected.length || !reason.trim() || !!page.error || page.loading}>Auswahl verbindlich zuordnen</button>
      </div>
    </fieldset>
    {error && <Notice tone="error" inView>{error}</Notice>}
    {result !== null && <Notice tone="success" confirmation onClose={() => setResult(null)}>{result === 1
      ? "1 Zahlung wurde zugeordnet. Die ursprüngliche Buchung bleibt erhalten."
      : `${result} Zahlungen wurden zugeordnet. Die ursprünglichen Buchungen bleiben erhalten.`}</Notice>}
  </form>;
}

export function ScopePaymentReconciliation({ scopeId }: { scopeId: string }) {
  const [open, setOpen] = useState(false);
  return <section className="card grid gap-4 [&>*]:!my-0"><h2>Altzahlungen zuordnen</h2>
    {open ? <PaymentReview key={scopeId} scopeId={scopeId} /> : <div className="actions"><button className="btn" onClick={() => setOpen(true)}>Altzahlungen prüfen</button></div>}
  </section>;
}
