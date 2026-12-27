import { useConfirm } from "../components/ui/useConfirm";
import { DataTable } from "../components/ui/table";
import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { headerRow } from "../lib/utils";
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
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { amountInputValue, amountReader } from "../lib/germanAmount";
import { bankAccountTypeLabels } from "../lib/domainLabels";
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

/**
 * A stored bank line reads „Bankkonto {Bezeichnung} ({CODE})“ (engine/vermoegensbericht.py) and stays as stored. The page shows the
 * account's name and its kind in German: the row already says „Bankkonto“ and the code is a wire value.
 */
function bankLineName(label: string) {
  const match = /^Bankkonto\s+(.*?)\s*\(([A-Z_]+)\)$/.exec(label.trim());
  if (!match) return label;
  const kind = Object.hasOwn(bankAccountTypeLabels, match[2]) ? bankAccountTypeLabels[match[2] as keyof typeof bankAccountTypeLabels] : match[2];
  return match[1] ? `${match[1]} (${kind})` : kind;
}

export function AssetReportDetailPage() {
  const confirm = useConfirm();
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
  const [generation, setGeneration] = useState(0);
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
      .catch((err) => { if (active) setError(err instanceof ApiError && err.status === 401 ? "Nicht authentifiziert." : errorMessage(err)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; pageGeneration.current += 1; };
  }, [runId, generation]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? "—";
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
        setActionError(errorMessage(err));
        setCorrectionDraft(correctionDraftRefusal(err));
      }
    } finally {
      if (pageGeneration.current === current) setBusy(false);
    }
  }

  async function handleFinalize() {
    if (build().refusal || await confirm({
      title: "Vermögensbericht finalisieren?",
      description: "Danach unveränderbar (GoBD).",
      action: "Finalisieren",
      destructive: true,
    })) send(finalizeAssetReport);
  }

  function itemEditor(items: AssetItemIn[], set: (v: AssetItemIn[]) => void, title: string) {
    return (
      <div className="grid gap-4 [&>*]:!my-0">
        <h3 className="text-base">{title} <span className="text-sm text-muted-foreground">(Verwalter-Angabe)</span></h3>
        {items.map((it, idx) => (
          <div className="actions" key={idx}>
            <input className="weg-item-label" type="text" placeholder="Bezeichnung" value={it.label}
              onChange={(e) => { const n = [...items]; n[idx] = { ...it, label: e.target.value }; set(n); }} />
            <input className="weg-item-amount" type="text" inputMode="decimal" placeholder="700,00" aria-label={itemLabel(title, it, idx)} value={it.amount}
              onChange={(e) => { const n = [...items]; n[idx] = { ...it, amount: e.target.value }; set(n); }} />
            <button className="btn btn--small" aria-label="Position entfernen" onClick={() => set(items.filter((_, i) => i !== idx))}>×</button>
          </div>
        ))}
        <div className="actions">
          <button className="btn btn--small" onClick={() => set([...items, { label: "", amount: "" }])}>+ Position</button>
        </div>
      </div>
    );
  }

  const reload = () => setGeneration(value => value + 1);
  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  const back = <p><Link to="/vermoegensberichte" className="list-back-link link">&larr; Alle Vermögensberichte</Link></p>;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!run) return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      {back}
      <h1>Vermögensbericht</h1>
      <ListState flush loading={false} error={error ?? "Vermögensbericht nicht gefunden."} retry={reload} empty={null} />
    </div>
  );
  const editor = build();
  const firstReserveIndex = run.lines.findIndex(line => RESERVE_LABELS[line.line_type]);

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      {back}
      <div className={headerRow}>
        <h1>
          Vermögensbericht{" "}
          <span className={`badge align-middle ${STATUS_CSS[run.status] ?? ""}`}>
            {STATUS_LABELS[run.status] ?? "Unbekannter Status"}
          </span>
        </h1>
        {isFinalized && (
          <div className="actions">
            <button className="btn btn--primary" onClick={() => runId && window.open(assetReportPdfUrl(runId), "_blank")}>PDF herunterladen</button>
          </div>
        )}
      </div>

      <WegDraftDelete key={`delete-${run.id}`} run={run} disabled={busy} />

      {actionError && (
        <Notice tone="error">
          <strong>Fehler:</strong> <BreakableText>{actionError}</BreakableText>
          {correctionDraft && correctionDraft.message === actionError && <CorrectionDraftLink draftId={correctionDraft.id} />}
        </Notice>
      )}
      {isFinalized && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Finalisiert und unveränderbar.
          {run.snapshot_sha256 && <div className="text-sm">Snapshot SHA-256: <code className="break-all">{run.snapshot_sha256}</code></div>}
        </Notice>
      )}

      <DocumentAddressees addressees={run.addressees} />

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Übersicht</h2>
        <DataTable><tbody>
          <tr><th scope="row">Objekt</th><td><Link to={`/objekte/${run.property_id}`} className="link"><BreakableText>{propName(run.property_id)}</BreakableText></Link></td></tr>
          <tr><th scope="row">Stichtag</th><td>{formatDate(run.period_end)}</td></tr>
          <tr><th scope="row">Engine-Version</th><td><code>{run.engine_version}</code></td></tr>
          {run.finalized_at && <tr><th scope="row">Finalisiert am</th><td>{formatDateTime(run.finalized_at)}</td></tr>}
        </tbody></DataTable>
      </div>

      <ReserveLedgerPanel key={`ledger-${run.id}`} runId={run.id} propertyId={run.property_id} status={run.status} disabled={busy} refreshKey={ledgerRefresh} onOpeningLoaded={setCurrentOpening}
        onChanged={() => { setLedgerVersion(v => v + 1); void run_(() => getWegRun(run.id)); }} />
      {isDraft && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Vermögenswerte erfassen</h2>
          <p className="text-sm text-muted-foreground">
            Zuführungen und Entnahmen werden aus Buchungen abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch. Der Anfangsbestand kann im ersten Rücklagenjahr mit Begründung importiert werden. Bitte prüfen Sie alle Kontostände zum Stichtag.
            Forderungen/Verbindlichkeiten sind manuelle Verwalter-Angaben (kein Buchungssaldo).
          </p>
          <p>Aktueller Anfangsbestand: {currentOpening === null ? 'Wird geladen …' : `${formatMoney(centsFromDecimal(currentOpening))}.`} Geben Sie bei einer Berichtigung den korrigierten Gesamtbestand und eine Begründung ein.</p>
          <div className="form-grid">
            <label>Rücklage Anfangsbestand
              <input type="text" inputMode="decimal" placeholder="700,00" value={opening} onChange={(e) => setOpening(e.target.value)} />
            </label>
            <label className="form-full-width">Begründung der Rücklagenwerte
              <textarea rows={3} value={reserveReason} maxLength={2000} onChange={e => setReserveReason(e.target.value)} />
            </label>
          </div>
          {accounts.length > 0 && <div className="form-grid select-caption-grid">
            {accounts.map((account) => {
              const refused = balanceRefusal?.field === balanceLabel(account);
              return <Fragment key={account.id}>
                <label><span><BreakableText>{balanceLabel(account)}</BreakableText></span>
                  <input inputMode="decimal" placeholder="Unbekannt" value={balances[account.id] ?? ""}
                    aria-invalid={refused} aria-describedby={refused ? `balance-error-${account.id}` : undefined}
                    onChange={(e) => { setBalances({ ...balances, [account.id]: e.target.value }); if (refused) setBalanceRefusal(null); }} />
                </label>
                {refused && <p id={`balance-error-${account.id}`} role="alert" className="error-text form-full-width"><BreakableText>{balanceRefusal.message}</BreakableText></p>}
              </Fragment>;
            })}
          </div>}
          {itemEditor(receivables, setReceivables, "Forderungen")}
          {itemEditor(payables, setPayables, "Verbindlichkeiten")}
      {run.status === "draft" && <FinancialCoverageReview key={ledgerVersion} kind="settlement" subjectId={run.id} values={editor.request} blocked={editor.refusal?.message} onSaved={() => { void run_(() => getWegRun(run.id)); }} />}
          <div className="actions">
            <button className="btn" disabled={busy} onClick={() => send(computeAssetReport)}>
              {busy ? "Berechnen…" : "Berechnen"}
            </button>
            <button className="btn btn--primary" disabled={busy} onClick={handleFinalize}>
              Finalisieren
            </button>
          </div>
        </div>
      )}

      <FinancialCorrectionControls key={run.id} run={run} />

      {run.lines.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Vermögensaufstellung</h2>
          <DataTable>
            <thead><tr><th>Position</th><th className="numeric">Betrag</th></tr></thead>
            <tbody>
              {run.lines.map((l, index) => {
                const isClosing = l.line_type === "RESERVE_CLOSING";
                const reserveLabel = RESERVE_LABELS[l.line_type];
                const note = reserveLabel ? l.note?.replace(/\bZufuehrungen\b/g, "Zuführungen") : l.note;
                return (
                  <Fragment key={l.id}>
                    {index === firstReserveIndex && <tr><th colSpan={2}>Erhaltungsrücklage</th></tr>}
                    <tr className={isClosing ? "font-bold" : undefined}>
                      <td>
                        {reserveLabel ?? LINE_LABELS[l.line_type] ?? <BreakableText>{l.label}</BreakableText>}
                        {!reserveLabel && l.label && LINE_LABELS[l.line_type] && l.label !== LINE_LABELS[l.line_type]
                          ? <span className="text-muted-foreground"> — <BreakableText>{l.line_type === "BANK_BALANCE" ? bankLineName(l.label) : l.label}</BreakableText></span> : null}
                        {note ? <div className="text-sm text-muted-foreground italic"><BreakableText>{note}</BreakableText></div> : null}
                      </td>
                      <td className="numeric">{formatMoney(centsFromDecimal(l.amount))}</td>
                    </tr>
                  </Fragment>
                );
              })}
            </tbody>
          </DataTable>
        </div>
      )}
    </div>
  );
}
