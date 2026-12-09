import { DocumentAddressees } from "../components/DocumentAddressees";
import { ReserveLedgerPanel } from "../components/ReserveLedgerPanel";
import { WegDraftDelete } from "../components/WegDraftDelete";
import { FinancialCoverageReview } from "../components/FinancialCoverageReview";
import { FinancialCorrectionControls } from "../components/FinancialCorrectionControls";
import { CorrectionDraftLink } from "../components/CorrectionDraftLink";
import { correctionDraftRefusal } from "../lib/correctionDraft";
/**
 * Vermoegensbericht detail (M4, §28 IV WEG): manual reserve / receivables /
 * payables inputs (clearly labelled "Verwalter-Angabe"), compute, finalize, PDF.
 * Reserve closing = opening + contributions - withdrawals (auto).
 */
import { Fragment, useEffect, useRef, useState } from "react";
import { useParams, Link } from "react-router-dom";
import {
  getWegRun,
  listBankAccounts,
  computeAssetReport,
  finalizeAssetReport,
  assetReportPdfUrl,
  listProperties,
} from "../api/endpoints";
import type { WegRun, AssetItemIn, AssetReportComputeRequest, Property, BankAccount } from "../api/types";
import { ApiError } from "../api/client";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { amountInputValue, amountReader } from "../lib/germanAmount";
import type { AmountRefusal } from "../lib/germanAmount";

const STATUS_LABELS: Record<string, string> = { draft: "Entwurf", finalized: "Finalisiert" };
const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };

const itemLabel = (title: string, item: AssetItemIn, idx: number) => `${title} · ${item.label || `Position ${idx + 1}`}`;
const balanceLabel = (account: BankAccount) => `Kontostand · ${account.label}`;
/** An account without a Kontostand is no amount to send: every account needs one, 0,00 for an empty account (#1155). */
const missingBalance = (account: BankAccount): AmountRefusal => ({
  field: balanceLabel(account), message: `${balanceLabel(account)}: Bitte den Kontostand zum Stichtag eingeben, bei einem leeren Konto 0,00.`,
});

const RESERVE_LABELS: Record<string, string> = {
  RESERVE_OPENING: "Anfangsbestand",
  RESERVE_CONTRIBUTION: "Zuführungen",
  RESERVE_WITHDRAWAL: "Entnahmen",
  RESERVE_CLOSING: "Endbestand",
};
const LINE_LABELS: Record<string, string> = {
  BANK_BALANCE: "Bankkonto",
  RECEIVABLE: "Forderung",
  PAYABLE: "Verbindlichkeit",
};

export function AssetReportDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const [run, setRun] = useState<WegRun | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [balances, setBalances] = useState<Record<string, string>>({});
  // The refusal of a Kontostand, shown at its field; any other refused amount is shown in the error card.
  const [balanceRefusal, setBalanceRefusal] = useState<AmountRefusal | null>(null);
  const [opening, setOpening] = useState("");
  const [currentOpening, setCurrentOpening] = useState<string | null>(null);
  const [reserveReason, setReserveReason] = useState("");
  const [ledgerVersion, setLedgerVersion] = useState(0);
  const [ledgerRefresh, setLedgerRefresh] = useState(0);
  const [receivables, setReceivables] = useState<AssetItemIn[]>([]);
  const [payables, setPayables] = useState<AssetItemIn[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  // The draft that a refused finalization names (#1117); shown only while its refusal text is the one on the page.
  const [correctionDraft, setCorrectionDraft] = useState<{ message: string; id: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const pageGeneration = useRef(0);

  const isDraft = run?.status === "draft";
  const isFinalized = run?.status === "finalized";

  useEffect(() => {
    if (!runId) return;
    let active = true;
    pageGeneration.current += 1; setBusy(false);
    setLoading(true); setRun(null); setError(null); setActionError(null); setBalanceRefusal(null);
    setAccounts([]); setBalances({}); setOpening(''); setReserveReason(''); setReceivables([]); setPayables([]);
    Promise.all([getWegRun(runId), listProperties()])
      .then(async ([r, pr]) => {
        const accounts = await listBankAccounts(r.property_id);
        if (active) {
          setRun(r); setProperties(pr); setAccounts(accounts);
          // What the last saved Datengrundlage holds, so that a reload shows the balances again (#1155).
          setBalances(Object.fromEntries((r.saved_bank_balances ?? []).map((saved) => [saved.bank_account_id, amountInputValue(saved.balance)])));
        }
      })
      .catch((err) => { if (active) setError(err instanceof ApiError && err.status === 401 ? "Nicht authentifiziert." : String(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; pageGeneration.current += 1; };
  }, [runId]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? id.slice(0, 8);
  }

  /** The request of the form and the first amount that is no amount; nothing is sent while there is one. */
  function build() {
    const amounts = amountReader();
    const items = (title: string, list: AssetItemIn[]) => list.map((it, idx) => ({ ...it, amount: amounts.required(itemLabel(title, it, idx), it.amount) }));
    const request: AssetReportComputeRequest = {
      reserve_opening_balance: amounts.optional("Rücklage Anfangsbestand", opening, null),
      reserve_override_reason: reserveReason,
      bank_balances: accounts.map((account) => ({ bank_account_id: account.id, label: account.label, account_type: account.account_type, balance: amounts.optional(balanceLabel(account), balances[account.id] ?? "", "") })),
      receivables: items("Forderungen", receivables),
      payables: items("Verbindlichkeiten", payables),
    };
    const empty = accounts.find((account) => !(balances[account.id] ?? "").trim());
    return { request, refusal: amounts.refusal ?? (empty ? missingBalance(empty) : null) };
  }

  function send(call: (runId: string, request: AssetReportComputeRequest) => Promise<WegRun>) {
    const { request, refusal } = build();
    const atAccount = refusal !== null && accounts.some((account) => balanceLabel(account) === refusal.field);
    setBalanceRefusal(atAccount ? refusal : null);
    if (refusal) setActionError(atAccount ? null : refusal.message);
    else if (runId) void run_(() => call(runId, request));
  }

  async function run_(fn: () => Promise<WegRun>) {
    const current = pageGeneration.current;
    setBusy(true);
    setActionError(null);
    try {
      const result = await fn();
      if (pageGeneration.current === current) { setRun(result); setLedgerRefresh(v => v + 1); }
    } catch (err) {
      if (pageGeneration.current === current) {
        setActionError(err instanceof ApiError ? err.message : String(err));
        setCorrectionDraft(correctionDraftRefusal(err));
      }
    } finally {
      if (pageGeneration.current === current) setBusy(false);
    }
  }

  function handleFinalize() {
    if (build().refusal || window.confirm("Vermögensbericht finalisieren? Danach unveränderbar (GoBD).")) send(finalizeAssetReport);
  }

  function itemEditor(items: AssetItemIn[], set: (v: AssetItemIn[]) => void, title: string) {
    return (
      <div style={{ marginTop: "1rem" }}>
        <h3 style={{ fontSize: "0.95rem", margin: "0 0 0.5rem" }}>{title} <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>(Verwalter-Angabe)</span></h3>
        {items.map((it, idx) => (
          <div key={idx} style={{ display: "flex", gap: "0.5rem", marginBottom: "0.4rem", flexWrap: "wrap" }}>
            <input type="text" placeholder="Bezeichnung" value={it.label}
              onChange={(e) => { const n = [...items]; n[idx] = { ...it, label: e.target.value }; set(n); }} />
            <input type="text" inputMode="decimal" placeholder="700,00" aria-label={itemLabel(title, it, idx)} value={it.amount} style={{ maxWidth: "140px" }}
              onChange={(e) => { const n = [...items]; n[idx] = { ...it, amount: e.target.value }; set(n); }} />
            <button className="btn btn--small" onClick={() => set(items.filter((_, i) => i !== idx))}>×</button>
          </div>
        ))}
        <button className="btn btn--small" onClick={() => set([...items, { label: "", amount: "" }])}>+ Position</button>
      </div>
    );
  }

  if (loading) return <p>Lade...</p>;
  if (!run) return <p className="error-text">{error ?? "Vermögensbericht nicht gefunden."}</p>;
  const editor = build();
  const firstReserveIndex = run.lines.findIndex(line => RESERVE_LABELS[line.line_type]);

  return (
    <div>
      <p style={{ marginBottom: "0.5rem" }}>
        <Link to="/vermoegensberichte" className="link">&larr; Alle Vermögensberichte</Link>
      </p>
      <h1 style={{ marginTop: 0 }}>
        Vermögensbericht{" "}
        <span className={`badge ${STATUS_CSS[run.status] ?? ""}`} style={{ fontSize: "0.8rem", verticalAlign: "middle" }}>
          {STATUS_LABELS[run.status] ?? run.status}
        </span>
      </h1>

      <WegDraftDelete key={`delete-${run.id}`} run={run} disabled={busy} />

      {actionError && (
        <div className="card" style={{ marginBottom: "1rem", background: "#ffebee", borderColor: "#ef9a9a" }}>
          <strong>Fehler:</strong> {actionError}
          {correctionDraft && correctionDraft.message === actionError && <CorrectionDraftLink draftId={correctionDraft.id} />}
        </div>
      )}
      {isFinalized && (
        <div className="card" style={{ marginBottom: "1rem", background: "#fff8e1", borderColor: "#ffcc02" }}>
          <strong>GoBD:</strong> Finalisiert und unveränderbar.
          {run.snapshot_sha256 && <div style={{ marginTop: "0.5rem", fontSize: "0.82rem" }}>Snapshot SHA-256: <code>{run.snapshot_sha256}</code></div>}
        </div>
      )}

      <DocumentAddressees addressees={run.addressees} />

      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Übersicht</h2>
        <table className="info-table"><tbody>
          <tr><td>Objekt</td><td><Link to={`/objekte/${run.property_id}`} className="link">{propName(run.property_id)}</Link></td></tr>
          <tr><td>Stichtag</td><td>{formatDate(run.period_end)}</td></tr>
          <tr><td>Engine-Version</td><td><code>{run.engine_version}</code></td></tr>
          {run.finalized_at && <tr><td>Finalisiert am</td><td>{formatDateTime(run.finalized_at)}</td></tr>}
        </tbody></table>
      </div>

      <ReserveLedgerPanel key={`ledger-${run.id}`} runId={run.id} propertyId={run.property_id} status={run.status} disabled={busy} refreshKey={ledgerRefresh} onOpeningLoaded={setCurrentOpening}
        onChanged={() => { setLedgerVersion(v => v + 1); void run_(() => getWegRun(run.id)); }} />
      {isDraft && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2>Vermögenswerte erfassen</h2>
          <p style={{ fontSize: "0.85rem", color: "var(--text-muted)" }}>
            Zuführungen und Entnahmen werden aus Buchungen abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch. Der Anfangsbestand kann im ersten Rücklagenjahr mit Begründung importiert werden. Bitte prüfen Sie alle Kontostände zum Stichtag.
            Forderungen/Verbindlichkeiten sind manuelle Verwalter-Angaben (kein Buchungssaldo).
          </p>
          <p>Aktueller Anfangsbestand: {currentOpening === null ? 'Wird geladen…' : formatMoney(centsFromDecimal(currentOpening))}. Geben Sie bei einer Berichtigung den korrigierten Gesamtbestand und eine Begründung ein.</p>
          <div className="form-grid">
            <label>Rücklage Anfangsbestand
              <input type="text" inputMode="decimal" placeholder="700,00" value={opening} onChange={(e) => setOpening(e.target.value)} />
            </label>
            <label className="form-full-width">Begründung der Rücklagenwerte
              <textarea rows={3} value={reserveReason} maxLength={2000} onChange={e => setReserveReason(e.target.value)} />
            </label>
          </div>
          {accounts.map((account) => {
            const refused = balanceRefusal?.field === balanceLabel(account);
            return <Fragment key={account.id}>
              <label>{balanceLabel(account)}
                <input inputMode="decimal" placeholder="Unbekannt" value={balances[account.id] ?? ""}
                  aria-invalid={refused} aria-describedby={refused ? `balance-error-${account.id}` : undefined}
                  onChange={(e) => { setBalances({ ...balances, [account.id]: e.target.value }); if (refused) setBalanceRefusal(null); }} />
              </label>
              {refused && <p id={`balance-error-${account.id}`} role="alert" className="error-text">{balanceRefusal.message}</p>}
            </Fragment>;
          })}
          {itemEditor(receivables, setReceivables, "Forderungen")}
          {itemEditor(payables, setPayables, "Verbindlichkeiten")}
      {run.status === "draft" && <FinancialCoverageReview key={ledgerVersion} kind="settlement" subjectId={run.id} values={editor.request} blocked={editor.refusal?.message} onSaved={() => { void run_(() => getWegRun(run.id)); }} />}
          <div className="form-actions" style={{ marginTop: "1rem" }}>
            <button className="btn btn--primary" disabled={busy} onClick={() => send(computeAssetReport)}>
              {busy ? "Berechnen..." : "Berechnen"}
            </button>
            <button className="btn btn--primary" style={{ background: "#2e7d32", borderColor: "#2e7d32" }} disabled={busy} onClick={handleFinalize}>
              Finalisieren
            </button>
          </div>
        </div>
      )}

      {isFinalized && (
        <div style={{ marginBottom: "1.5rem" }}>
          <button className="btn btn--primary" onClick={() => runId && window.open(assetReportPdfUrl(runId), "_blank")}>PDF herunterladen</button>
        </div>
      )}

      <FinancialCorrectionControls key={run.id} run={run} />

      {run.lines.length > 0 && (
        <div className="card">
          <h2>Vermögensaufstellung</h2>
          <table className="data-table">
            <thead><tr><th>Position</th><th style={{ textAlign: "right" }}>Betrag</th></tr></thead>
            <tbody>
              {run.lines.map((l, index) => {
                const isClosing = l.line_type === "RESERVE_CLOSING";
                const reserveLabel = RESERVE_LABELS[l.line_type];
                const note = reserveLabel ? l.note?.replace(/\bZufuehrungen\b/g, "Zuführungen") : l.note;
                return (
                  <Fragment key={l.id}>
                    {index === firstReserveIndex && <tr><th colSpan={2}>Erhaltungsrücklage</th></tr>}
                    <tr style={isClosing ? { fontWeight: 700 } : undefined}>
                      <td>
                        {reserveLabel ?? LINE_LABELS[l.line_type] ?? l.label}
                        {!reserveLabel && l.label && LINE_LABELS[l.line_type] && l.label !== LINE_LABELS[l.line_type]
                          ? <span style={{ color: "var(--text-muted)" }}> — {l.label}</span> : null}
                        {note ? <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", fontStyle: "italic" }}>{note}</div> : null}
                      </td>
                      <td style={{ fontFamily: "var(--mono)", textAlign: "right" }}>{formatMoney(centsFromDecimal(l.amount))}</td>
                    </tr>
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
