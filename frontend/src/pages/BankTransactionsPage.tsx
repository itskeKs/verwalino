import { centsFromDecimal, countOf, formatDate, formatIban, formatMoney, formatMonthYear } from "../lib/format";
import { paymentStatusLabels } from "../lib/domainLabels";
import { ListState } from "../components/ui/list-state";
import { MonthSelect } from "../components/ui/month-select";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { FileField } from "../components/ui/file-field";
import { Select } from "../components/ui/select";
import { ListBackLink } from "../components/ListBackLink";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { amountInputValue, parseGermanAmount } from "../lib/germanAmount";
import { ApiError, errorMessage } from "../api/client";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  getBankAccount, importBankTransactions, listBankMatchingTransactions,
  assignBankTransaction, ignoreBankTransaction, listUnits, listLeases,
  listOwnership, listTenantProfiles, listOwnerProfiles, listPersons, listCostEntries,
} from "../api/endpoints";
import type {
  BankAccount, BankImportResult, BankTransactionWithSuggestions, BankTransactionStatus,
  BankAssignmentLine, BankMatchSuggestion, BankMatchLine, LeaseRecord, PaymentMutationResult,
  OwnerProfile, TenantProfile, Person, Unit, OwnershipRecord, CostEntry,
} from "../api/types";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { isWorkLayoutMobile, subscribeToWorkLayout } from "../components/navigation";
import "./DashboardPage.css";
import "./BankTransactionsPage.css";
import { PaymentAccountWarning } from "../components/PaymentAccountWarning";
import { BANK_PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";
import { ReserveEvidenceFields } from "../components/ReserveEvidenceFields";
import { PaymentUnitSelect } from "../components/PaymentUnitSelect";
import { chosenUnit, unitsHeldBy } from "../lib/paymentUnit";
import { useAuth } from "../auth/useAuth";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "../components/ui/dialog";

const STATUS_LABELS: Record<BankTransactionStatus, string> = {
  NEU: "Neu",
  ZUGEORDNET: "Zugeordnet",
  IGNORIERT: "Ignoriert",
};

const CONFIDENCE_LABELS: Record<BankMatchSuggestion["confidence"], string> = {
  LOW: "geringe Übereinstimmung",
  MEDIUM: "mittlere Übereinstimmung",
  HIGH: "hohe Übereinstimmung",
};

// Decimal strings are formatted without converting monetary values to floating point.
function money(amount: string): string {
  return formatMoney(centsFromDecimal(amount));
}

// Inside an <option> no element can hold a sum together: the space before the sign does not break instead.
function optionMoney(amount: string): string {
  return money(amount).replace(" ", "\u00a0");
}

function date(value: string | null): string {
  if (!value) return "—";
  return formatDate(value);
}

export function BankTransactionsPage() {
  const { id } = useParams<{ id: string }>();
  return id ? <AccountTransactions key={id} id={id} /> : <p className="error-text">Bankkonto fehlt.</p>;
}

function AccountTransactions({ id }: { id: string }) {
  const { session } = useAuth();
  const [accessDenied, setAccessDenied] = useState(false);
  const canWrite = !accessDenied && (session?.role === "OWNER_ADMIN" || session?.role === "CLERK");
  const [searchParams, setSearchParams] = useSearchParams();
  const mobile = useSyncExternalStore(subscribeToWorkLayout, isWorkLayoutMobile);
  const location = useLocation();
  const navigate = useNavigate();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const historyDossierId = typeof location.state?.bankDossier === "string" ? location.state.bankDossier : null;
  const initialLocationKey = useRef(location.key);
  const handledStaleDossier = useRef<string | null>(null);
  const receipt = useRef<HTMLDivElement>(null);
  const dossierHeading = useRef<HTMLHeadingElement>(null);
  const dossierPanel = useRef<HTMLElement>(null);
  const splitTrigger = useRef<HTMLButtonElement | null>(null);
  const openDossier = useRef<string | null>(null);
  const rowButtons = useRef(new Map<string, HTMLButtonElement>());
  const returnTo = useRef<string | null>(null);
  const listScroll = useRef(0);
  const [account, setAccount] = useState<BankAccount | null>(null);
  const [accountError, setAccountError] = useState<string | null>(null);
  const [items, setItems] = useState<BankTransactionWithSuggestions[]>([]);
  const [status, setStatus] = useState<BankTransactionStatus | "">("NEU");
  const [offsets, setOffsets] = useState([0]);
  const [pagingDirection, setPagingDirection] = useState<"previous" | "next" | null>(null);
  const offset = offsets[offsets.length - 1];
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<BankImportResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [success, setSuccess] = useState<{
    message: string;
    payments: PaymentMutationResult[];
    transaction?: BankTransactionWithSuggestions;
    costAssignment?: boolean;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<BankTransactionWithSuggestions | null>(null);
  const [mutationError, setMutationError] = useState<{ item: BankTransactionWithSuggestions; message: string } | null>(null);
  const [mutatingId, setMutatingId] = useState<string | null>(null);
  const mutating = mutatingId !== null;
  const mutationLock = useRef(false);
  const importLock = useRef(false);
  const fileVersion = useRef(0);
  const statusSelect = useRef<HTMLButtonElement>(null);
  const listHeading = useRef<HTMLHeadingElement>(null);
  const showPrevious = offsets.length > 1 || (loading && pagingDirection === "previous");
  const showNext = (!listError && nextOffset !== null) || (loading && pagingDirection === "next");
  const mounted = useRef(false);
  const accessVersion = useRef(0);
  // The server refuses a statement for an ended account, so neither the button nor the form is offered for one.
  const ended = account?.is_active === false;
  const showImport = canWrite && !ended && searchParams.get("import") === "1";
  // The unit numbers of the suggestions that name a unit (#1125); nothing is fetched while no suggestion names one.
  const [unitNumbers, setUnitNumbers] = useState<Record<string, string> | null>(null);
  const [unitError, setUnitError] = useState(false);
  const suggestsUnits = items.some(item => (item.suggestions ?? []).some(suggestion => suggestion.lines.some(line => line.unit_id)));
  const accountProperty = account?.property_id;
  useEffect(() => {
    if (!suggestsUnits || !accountProperty) return;
    let cancelled = false;
    listUnits(accountProperty).then(units => {
      if (!cancelled) {
        setUnitNumbers(Object.fromEntries(units.map(unit => [unit.id, unit.number])));
        setUnitError(false);
      }
    }).catch(() => { if (!cancelled) setUnitError(true); });
    return () => { cancelled = true; };
  }, [suggestsUnits, accountProperty]);

  const loseAccess = useCallback(() => {
    accessVersion.current++;
    fileVersion.current++;
    setAccessDenied(true);
    setEditing(null);
    setItems([]);
    setSelectedId(null);
    setAccount(null);
    setNextOffset(null);
    setFile(null);
    setPreview(null);
    setSuccess(current => current ? { message: current.message, payments: [] } : null);
    setBusy(false);
    setMutatingId(null);
    setMutationError(null);
  }, []);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (accessDenied) return;
    let cancelled = false;
    const version = accessVersion.current;
    getBankAccount(id).then(value => {
      if (!cancelled && version === accessVersion.current) setAccount(value);
    }).catch(error => {
      if (!cancelled && version === accessVersion.current) setAccountError(errorMessage(error));
    });
    return () => { cancelled = true; };
  }, [id, accessDenied]);

  useEffect(() => {
    let cancelled = false;
    const version = accessVersion.current;
    listBankMatchingTransactions(id, status === "" ? "ALL" : status, offset).then(result => {
      if (cancelled || version !== accessVersion.current) return;
      setAccessDenied(false);
      setItems(result.items);
      setNextOffset(result.next_offset);
    }).catch(error => {
      if (!cancelled && version === accessVersion.current) {
        if (error instanceof ApiError && [401, 403, 404].includes(error.status)) loseAccess();
        setListError(errorMessage(error));
      }
    }).finally(() => {
      if (!cancelled) {
        setLoading(false);
        setPagingDirection(null);
      }
    });
    return () => { cancelled = true; };
  }, [id, status, offset, revision, loseAccess]);

  const dossierId = historyDossierId === selectedId && items.some(item => item.id === historyDossierId) ? historyDossierId : null;
  const selected = items.find(item => item.id === (mobile ? dossierId : selectedId ?? dossierId)) ?? (mobile ? undefined : items[0]);
  const activeId = selected?.id;
  const showingDossier = mobile && Boolean(selected);

  useEffect(() => {
    // Suppress duplicate effects only during this visit. Forward can revisit the same key.
    if (!historyDossierId || dossierId) {
      handledStaleDossier.current = null;
      return;
    }
    if (handledStaleDossier.current === location.key) return;
    handledStaleDossier.current = location.key;
    // A file opened from this list has a preceding list entry. On reload, return to that entry
    // so the user's next Back leaves the list. A stale entry reached otherwise is cleared in place.
    if (location.key === initialLocationKey.current && typeof location.state.bankDossierFrom === "string") {
      navigate(-1);
    } else {
      const state = { ...location.state };
      delete state.bankDossier;
      delete state.bankDossierFrom;
      navigate(location, { replace: true, state });
    }
  }, [historyDossierId, dossierId, location, navigate]);

  useLayoutEffect(() => {
    if (!showingDossier && success?.transaction) receipt.current?.focus();
  }, [showingDossier, success]);

  useLayoutEffect(() => {
    openDossier.current = dossierId;
    if (dossierPanel.current) dossierPanel.current.scrollTop = 0;
    if (showingDossier && activeId) {
      returnTo.current = activeId;
      dossierHeading.current?.focus();
    } else if (returnTo.current !== null) {
      const row = rowButtons.current.get(returnTo.current);
      (row ?? statusSelect.current)?.focus({ preventScroll: true });
      const main = statusSelect.current?.closest("main");
      if (main) main.scrollTop = listScroll.current;
      returnTo.current = null;
    }
  }, [showingDossier, dossierId, activeId]);

  function selectTransaction(item: BankTransactionWithSuggestions) {
    setSelectedId(item.id);
    if (mutationError?.item.id === item.id) setMutationError(null);
    setSuccess(null);
    if (mobile) {
      listScroll.current = statusSelect.current?.closest("main")?.scrollTop ?? 0;
      navigate(location, { state: { ...location.state, bankDossier: item.id, bankDossierFrom: location.key } });
    } else {
      dossierHeading.current?.focus({ preventScroll: true });
    }
  }

  function resetList() {
    setSelectedId(null);
    setLoading(true);
    setListError(null);
    setItems([]);
    setNextOffset(null);
    setPagingDirection(null);
  }

  function changeStatus(value: BankTransactionStatus | "") {
    resetList();
    setStatus(value);
    setOffsets([0]);
  }

  // The empty-state button vanishes with the reload, so the focus moves to the filter it changed.
  function showOtherStatus(value: BankTransactionStatus | "") {
    changeStatus(value);
    statusSelect.current?.focus();
  }

  function changeFile(value: File | null) {
    fileVersion.current += 1;
    setFile(value);
    setPreview(null);
    setImportError(null);
    setSuccess(null);
  }

  async function runImport(dryRun: boolean) {
    if (!canWrite || !file || importLock.current || (!dryRun && !preview)) return;
    importLock.current = true;
    setBusy(true);
    setImportError(null);
    setSuccess(null);
    if (dryRun) setPreview(null);
    const version = fileVersion.current;
    const access = accessVersion.current;
    try {
      const result = await importBankTransactions(id, file, dryRun);
      if (!mounted.current || access !== accessVersion.current) return;
      if (dryRun) {
        if (version === fileVersion.current) setPreview(result);
      } else {
        if (version === fileVersion.current) {
          setPreview(null);
          setSuccess({ message: `${countOf(result.imported_count, "neuer Umsatz", "neue Umsätze")} importiert.`, payments: [] });
        }
        resetList();
        setOffsets([0]);
        setRevision(value => value + 1);
      }
    } catch (error) {
      if (mounted.current && access === accessVersion.current && version === fileVersion.current) setImportError(errorMessage(error));
    } finally {
      importLock.current = false;
      if (mounted.current && access === accessVersion.current) setBusy(false);
    }
  }

  async function mutate(item: BankTransactionWithSuggestions, lines?: BankAssignmentLine[] | string) {
    if (!canWrite || !account || item.status !== "NEU" || mutationLock.current) return;
    mutationLock.current = true;
    setMutatingId(item.id);
    setMutationError(null);
    setSuccess(null);
    const access = accessVersion.current;
    try {
      const result = lines ? await assignBankTransaction(item.id, lines) : await ignoreBankTransaction(item.id);
      if (!mounted.current || access !== accessVersion.current) return;
      setEditing(null);
      setItems(current => current.map(row => row.id === item.id ? { ...row, status: result.status, suggestions: [] } : row));
      const payments = "payments" in result ? result.payments : [];
      setSuccess({
        message: payments.some(payment => payment.status === "draft")
          ? "Rücklagenentnahme als Entwurf übernommen. Bitte ergänzen Sie in der Zahlung den bestätigten Kostenbeleg und den Beschluss vor dem Buchen."
          : lines ? "Umsatz zugeordnet." : "Umsatz ignoriert.",
        payments,
        transaction: item,
        costAssignment: typeof lines === "string",
      });
      if (openDossier.current === item.id) {
        // A successful action returns to the receipt. Only Back restores the list position.
        returnTo.current = null;
        navigate(-1);
      }
      setListError(null);
      setLoading(true);
      setRevision(value => value + 1);
    } catch (error) {
      if (mounted.current && access === accessVersion.current) setMutationError({ item, message: errorMessage(error) });
    } finally {
      mutationLock.current = false;
      if (mounted.current && access === accessVersion.current) setMutatingId(null);
    }
  }

  function openSplit(item: BankTransactionWithSuggestions) {
    if (!canWrite || !account || mutationLock.current) return;
    setMutationError(null);
    setSuccess(null);
    setEditing(item);
  }

  function acceptSuggestion(item: BankTransactionWithSuggestions) {
    if (!canWrite || !account || mutationLock.current) return;
    const lines = directSuggestionLines(item);
    if (lines) void mutate(item, lines);
    else openSplit(item);
  }

  const failedItem = mutationError?.item;
  const errorInFile = canWrite && selected?.status === "NEU" && selected.id === failedItem?.id;
  const directLines = selected && directSuggestionLines(selected);
  const selectedSuggestions = selected?.status === "NEU" ? selected.suggestions ?? [] : [];
  const selectedUnitLabelsPending = selectedSuggestions.some(suggestion => suggestion.lines.some(line => line.unit_id)) && !!accountProperty && !unitNumbers;
  const backLink = <ListBackLink to="/bankkonten" className="link">← Bankkonten</ListBackLink>;

  // Until the account is known the page holds only its head: a list shown before would move down when the name and the IBAN arrive.
  if (!account && !accountError && !accessDenied && !showingDossier) return (
    <div className="today paged-list bank-review grid gap-6 [&>*]:!my-0" data-layout={mobile ? "mobile" : "desktop"}>
      <div className="bank-review-head grid gap-4 [&>*]:!my-0">
        {backLink}
        <h1>Umsätze</h1>
        <ListState loading error={null} empty={null} />
      </div>
    </div>
  );

  return (
    <div className="today paged-list bank-review grid gap-6 [&>*]:!my-0" data-layout={mobile ? "mobile" : "desktop"} data-receipt={!!success || undefined} style={{ overflowAnchor: "none" }}>
      <div hidden={showingDossier} className="bank-review-head grid gap-4 [&>*]:!my-0">
      {backLink}
      <h1>Umsätze{account && <> – <BreakableText>{account.label}</BreakableText></>}</h1>
      {account?.iban && <p>{formatIban(account.iban)}</p>}
      {accountError && <Notice tone="error">Bankkonto konnte nicht geladen werden. {accountError}</Notice>}
      {canWrite && ended && <Notice tone="info">Dieses Bankkonto ist beendet. Neue Umsätze können nicht importiert werden.</Notice>}
      {canWrite && !ended && !showImport && <button className="btn btn--primary" onClick={() => {
        const params = new URLSearchParams(searchParams);
        params.set("import", "1");
        setSearchParams(params, { state: location.state });
      }}>Kontoauszug importieren</button>}

      {showImport && <section className="card grid gap-4 [&>*]:!my-0" aria-label="Kontoauszug importieren">
        <h2>Kontoauszug importieren</h2>
        <p>Datei auswählen, Vorschau prüfen und anschließend ausdrücklich übernehmen.</p>
        <FileField caption="Kontoauszug" accept=".csv,text/csv,.xml,application/xml,text/xml,.zip,application/zip" disabled={busy && preview !== null} onChange={event => changeFile(event.target.files?.[0] ?? null)} />
        <div className="actions"><button type="button" className="btn" disabled={!file || busy} onClick={() => void runImport(true)}>{busy ? "Bitte warten…" : "Vorschau erstellen"}</button></div>
        {importError && <Notice tone="error">{importError}</Notice>}
        {preview && <div className="grid gap-4 [&>*]:!my-0">
          <h3>Importvorschau</h3>
          <p>{countOf(preview.count, "Umsatz", "Umsätze")}: {preview.new_count} neu, {countOf(preview.duplicate_count, "Dublette", "Dubletten")}.</p>
          <p>Zeitraum: {date(preview.date_from)} bis {date(preview.date_to)}</p>
          <p>Gesamtbetrag: <span className="amount">{money(preview.total_amount)}</span> · Davon neu: <span className="amount">{money(preview.new_total_amount)}</span></p>
          {preview.preview_truncated && <p>Vorschau gekürzt. Die Übernahme umfasst alle oben gezählten Umsätze der Datei.</p>}
          <DataTable wide="xl">
            {/* The IBAN column asks for its printed width, as in the account list: one line while the other words leave room. */}
            <colgroup>
              <col span={3} />
              <col style={{ width: `calc(${Math.max(0, ...preview.transactions.map(item => item.counterparty_iban ? formatIban(item.counterparty_iban).length : 0))}ch + 24px)` }} />
              <col span={3} />
            </colgroup>
            <thead><tr><th>Buchung</th><th>Wertstellung</th><th>Gegenpartei</th><th>IBAN</th><th>Verwendungszweck</th><th className="numeric">Betrag</th><th>Importstatus</th></tr></thead>
            <tbody>{preview.transactions.map((item, index) => <tr key={`${item.import_hash}:${index}`}>
              <td>{date(item.booking_date)}</td><td>{date(item.value_date)}</td><td><BreakableText>{item.counterparty_name ?? "—"}</BreakableText></td><td>{item.counterparty_iban ? formatIban(item.counterparty_iban) : "—"}</td><td><BreakableText>{item.purpose ?? "—"}</BreakableText></td><td className="numeric">{money(item.amount)}</td><td>{item.is_duplicate ? "Dublette" : "Neu"}</td>
            </tr>)}</tbody>
          </DataTable>
          <div className="actions"><button type="button" className="btn btn--primary" disabled={busy} onClick={() => void runImport(false)}>Übernehmen</button></div>
        </div>}
      </section>}

      </div>
      {!editing && failedItem && !errorInFile && (
        <Notice tone="error" inView onClose={() => setMutationError(null)}>
          {date(failedItem.booking_date)} · <span className="amount">{money(failedItem.amount)}</span> · <BreakableText>{failedItem.purpose ?? "—"}</BreakableText>: {mutationError.message}
        </Notice>
      )}
      {success && (
        <Notice tone="success" confirmation onClose={() => setSuccess(null)}><div ref={receipt} tabIndex={success.transaction ? -1 : undefined} className="relative max-h-[50dvh] grid gap-2 overflow-y-auto [&>*]:!my-0">
          <p>{success.message}</p>
          {success.transaction && <p>{date(success.transaction.booking_date)} · <BreakableText>{success.transaction.counterparty_name ?? "Unbekannte Gegenpartei"}</BreakableText> · <span className="amount">{money(success.transaction.amount)}</span></p>}
          {success.costAssignment && <p>Mit einer bestehenden Kostenposition verknüpft.</p>}
          {success.payments.map(payment => payment.amount && (
            <div key={payment.id} className="grid gap-2 [&>*]:!my-0">
              <Link className="link underline" to={`/zahlungen/${payment.id}`}>
                {BANK_PAYMENT_TYPE_LABELS[payment.payment_type] ?? "—"} · <span className="amount">{money(payment.amount)}</span>
              </Link>
              <p>{paymentStatusLabels[payment.status] ?? "—"}</p>
              {payment.account_type_warning && <PaymentAccountWarning code={payment.account_type_warning} />}
            </div>
          ))}
        </div></Notice>
      )}
      {editing && canWrite && <SplitDialog transaction={editing} account={account} busy={mutating} error={mutationError?.item.id === editing.id ? mutationError.message : null}
        onClose={() => { if (!mutationLock.current) { setEditing(null); setMutationError(null); } }}
        onReturnFocus={() => {
          if (receipt.current) receipt.current.focus();
          else if (splitTrigger.current?.isConnected && !splitTrigger.current.disabled) splitTrigger.current.focus();
        }}
        onSubmit={lines => void mutate(editing, lines)} />}
      <div className="today-workspace !gap-6 [&>*]:!my-0">
      <section className="today-queue grid gap-4 content-start [&>*]:!my-0" aria-label="Umsatzliste" hidden={showingDossier}>
      <div className="today-list-heading"><h2 ref={listHeading} tabIndex={-1}>Umsätze</h2></div>
      <div className="select-caption-stack">
        <label htmlFor="bank-transaction-status">Status</label>
        <Select id="bank-transaction-status" ref={statusSelect} value={status} onChange={event => changeStatus(event.target.value as BankTransactionStatus | "")}>
          <option value="">Alle</option>
          {Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
      {listError && <ListState loading={false} error={listError} retry={() => { resetList(); setRevision(value => value + 1); }} empty={null} />}
      {loading && items.length === 0 ? <ListState loading error={null} empty={null} /> : items.length === 0 ? !listError && (status === "" ? <ListState loading={false} error={null} empty="Keine Umsätze vorhanden." flush /> : <div className="grid gap-4 [&>*]:!my-0">
        <ListState loading={false} error={null} empty={`Keine Umsätze mit Status ${STATUS_LABELS[status]}.`} flush />
        <p className="actions [&>*]:!my-0">
          {status === "NEU" && <button type="button" className="link-button" onClick={() => showOtherStatus("ZUGEORDNET")}>Zugeordnete Umsätze anzeigen</button>}
          <button type="button" className="link-button" onClick={() => showOtherStatus("")}>Alle Umsätze anzeigen</button>
        </p>
      </div>) : <DataTable wide="xl">
          <thead><tr><th>Buchung</th><th>Gegenpartei</th><th>Verwendungszweck</th><th className="numeric">Betrag</th><th>Status</th><th><span className="sr-only">Auswahl</span></th></tr></thead>
          <tbody>{items.map(item => <tr key={item.id} className={selected?.id === item.id ? "bg-accent" : undefined}>
            <td>{date(item.booking_date)}</td><td><BreakableText>{item.counterparty_name ?? "—"}</BreakableText></td><td><BreakableText>{item.purpose ?? "—"}</BreakableText></td><td className="numeric">{money(item.amount)}</td><td>{STATUS_LABELS[item.status]}</td>
            <td><button type="button" className="today-row-arrow aria-[current=true]:bg-primary aria-[current=true]:text-primary-foreground" aria-current={selected?.id === item.id ? "true" : undefined}
              aria-label={`Umsatz prüfen: ${item.counterparty_name ?? "Unbekannte Gegenpartei"}, ${date(item.booking_date)}, ${money(item.amount)}, ${item.purpose ?? ""}`}
              ref={button => { if (button) rowButtons.current.set(item.id, button); else rowButtons.current.delete(item.id); }}
              disabled={mutating} onClick={() => selectTransaction(item)}><ArrowRight size={17} aria-hidden="true" /></button></td>
          </tr>)}</tbody>
        </DataTable>}
      {(showPrevious || showNext) && <div className="form-actions form-full-width !my-0 [&>*]:!my-0">
        {showPrevious && <button className="btn" disabled={loading} onClick={() => {
          listHeading.current?.focus();
          resetList();
          setPagingDirection("previous");
          setOffsets(value => value.slice(0, -1));
        }}>Zurück</button>}
        {showNext && <button className="btn" disabled={loading} onClick={() => {
          if (nextOffset !== null) {
            listHeading.current?.focus();
            resetList();
            setPagingDirection("next");
            setOffsets(value => [...value, nextOffset]);
          }
        }}>Weiter</button>}
      </div>}
      </section>
      {(!mobile || showingDossier) && <section className="today-dossier bank-review-dossier [&>*]:!my-0" aria-label="Umsatzakte" ref={dossierPanel}>
        {showingDossier && <button className="today-back" type="button" onClick={() => navigate(-1)} disabled={mutating}><ArrowLeft size={17} aria-hidden="true" />Zurück zu den Umsätzen</button>}
        {showingDossier ? <h1 tabIndex={-1} ref={dossierHeading}>Umsatzakte</h1> : <h2 tabIndex={-1} ref={dossierHeading}>Umsatzakte</h2>}
        {selected ? <>
          <TransactionContext transaction={selected} account={account} accountError={accountError} />
          {showingDossier && accountError && <Notice tone="error">{accountError}</Notice>}
          {selected.status === "NEU" ? <>
            <h3>Vorgeschlagene Zuordnung</h3>
            {selectedSuggestions.length === 0 && <p>Kein Zuordnungsvorschlag vorhanden. Der Umsatz kann offen bleiben.</p>}
            {selectedUnitLabelsPending && <p>{unitError ? "Einheiten konnten nicht geladen werden." : "Einheiten werden geladen…"}</p>}
            {selectedSuggestions.map((candidate, index) => <SuggestionDetails key={index} suggestion={candidate} unitNumbers={unitNumbers ?? {}} />)}
            {selectedSuggestions.length > 1 && <p>Der Umsatz kann offen bleiben.</p>}
            {canWrite && <div className="bank-review-actions">
              {!editing && mutatingId === selected.id && <p role="status">Bitte warten…</p>}
              {!editing && errorInFile && mutationError && <Notice tone="error">{mutationError.message}</Notice>}
              {selectedSuggestions.length > 0 && <div>
                <p>{directLines ? directLines.some(line => line.payment_type === "RUECKLAGENENTNAHME") ? "Rücklagenentnahmen ohne Belege werden als Entwurf übernommen." : "Zahlungen werden gebucht und der Umsatz wird zugeordnet." : "Beträge und Ziele vor dem Buchen prüfen."}</p>
                <button className="btn w-full btn--primary" disabled={mutating || !account} onClick={event => {
                  splitTrigger.current = event.currentTarget;
                  acceptSuggestion(selected);
                }}>Vorschlag übernehmen</button>
              </div>}
              <div><p>Aufteilung prüfen und Beträge bearbeiten.</p><button className="btn w-full" disabled={mutating || !account} onClick={event => {
                splitTrigger.current = event.currentTarget;
                openSplit(selected);
              }}>Aufteilen</button></div>
              <div><p>Der Umsatz wird ohne Zuordnung als ignoriert markiert.</p><button className="btn w-full" disabled={mutating || !account} onClick={() => void mutate(selected)}>Ignorieren</button></div>
            </div>}
            {!canWrite && <p>Sie können den Umsatz ansehen.</p>}
          </> : selected.status === "ZUGEORDNET" ? <div className="grid gap-2 [&>*]:!my-0">
            <h3>Zuordnung gespeichert</h3>
            {selected.cost_entry_id ? <p>Mit einer bestehenden Kostenposition verknüpft.</p> : <Link className="link underline" to={`/zahlungen?bank_account_id=${id}`}>Zahlungen dieses Bankkontos anzeigen</Link>}
          </div> : <p>Umsatz ignoriert.</p>}
        </> : <p className="today-muted">{loading ? "Umsätze werden geladen…" : listError ? "Umsätze konnten nicht geladen werden." : "Kein Umsatz zum Anzeigen."}</p>}
      </section>}
      </div>
    </div>
  );
}

const TENANT_TYPES = new Set(["KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "KAUTION"]);
const OWNER_TYPES = new Set(["HAUSGELD_VORSCHUSS", "RUECKLAGENANTEIL", "SONDERZAHLUNG"]);

// API decimal strings only (typed text goes through splitInput); no Number/parseFloat conversion: amounts stay exact.
function cents(value: string): bigint | null {
  if (typeof value !== "string") return null;
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim());
  if (!match) return null;
  const amount = BigInt(match[2]) * 100n + BigInt((match[3] ?? "").padEnd(2, "0"));
  return match[1] ? -amount : amount;
}
function decimal(value: bigint): string {
  const absolute = value < 0n ? -value : value;
  return `${value < 0n ? "-" : ""}${absolute / 100n}.${String(absolute % 100n).padStart(2, "0")}`;
}
function positiveAmount(value: string): string | null {
  const amount = cents(value);
  return amount !== null && amount > 0n && amount <= 99999999999999n ? decimal(amount) : null;
}
// A typed split amount is read by the one German parser only; text that is no amount stays "" and is refused.
function splitInput(value: string): string {
  return parseGermanAmount(value) ?? "";
}
function validLine(line: BankAssignmentLine): boolean {
  const lease = Boolean(line.lease_agreement_id);
  const owner = Boolean(line.owner_profile_id);
  return Object.hasOwn(BANK_PAYMENT_TYPE_LABELS, line.payment_type) && positiveAmount(line.amount) !== null
    && Number.isInteger(line.period_year) && line.period_year >= 1 && line.period_year <= 9999
    && Number.isInteger(line.period_month) && line.period_month >= 1 && line.period_month <= 12
    && (line.payment_type === "RUECKLAGENENTNAHME" ? !lease && !owner && !line.tenant_profile_id : lease !== owner && !(owner && line.tenant_profile_id))
    && (!TENANT_TYPES.has(line.payment_type) || lease) && (!OWNER_TYPES.has(line.payment_type) || owner);
}
function coversTransaction(lines: BankAssignmentLine[], amount: string): boolean {
  const total = cents(amount);
  return total !== null && lines.length > 0 && lines.length <= 100 && lines.every(validLine)
    && lines.reduce((sum, line) => sum + cents(line.amount)!, 0n) === (total < 0n ? -total : total);
}
function suggestionLines(suggestion: BankMatchSuggestion, amount: string): BankAssignmentLine[] | null {
  const lines = suggestion.lines.map(line => ({
    payment_type: line.payment_type, amount: line.amount === null ? "" : positiveAmount(line.amount) ?? "",
    period_year: line.period_year, period_month: line.period_month,
    ...(line.lease_agreement_id ? { lease_agreement_id: line.lease_agreement_id } : {}),
    ...(line.tenant_profile_id ? { tenant_profile_id: line.tenant_profile_id } : {}),
    ...(line.owner_profile_id ? { owner_profile_id: line.owner_profile_id } : {}),
    ...(line.unit_id ? { unit_id: line.unit_id } : {}),
  }));
  return coversTransaction(lines, amount) ? lines : null;
}
function directSuggestionLines(item: BankTransactionWithSuggestions) {
  const candidates = item.suggestions ?? [];
  const candidate = candidates[0];
  if (candidates.length !== 1 || (candidate.confidence !== "HIGH" && candidate.confidence !== "MEDIUM") || candidate.requires_review !== false || cents(candidate.unallocated_amount) !== 0n) return null;
  return suggestionLines(candidate, item.amount);
}

function TransactionContext({ transaction, account, accountError }: { transaction: BankTransactionWithSuggestions; account: BankAccount | null; accountError: string | null }) {
  return <div className="today-dossier-heading bank-transaction-context grid gap-2 [&>*]:!my-0">
    <h3>Umsatz: <span className="amount">{money(transaction.amount)}</span></h3>
    <p>{(cents(transaction.amount) ?? 0n) < 0n ? "Ausgang" : "Eingang"} · {STATUS_LABELS[transaction.status]}</p>
    <p>Bankkonto: <BreakableText>{account?.label ?? (accountError ? "Bankkonto konnte nicht geladen werden." : "Bankkonto wird geladen…")}</BreakableText></p>
    <p>Buchung: {date(transaction.booking_date)} · Wertstellung: {date(transaction.value_date)}</p>
    <p>Gegenpartei: <BreakableText>{transaction.counterparty_name ?? "Unbekannte Gegenpartei"}</BreakableText></p>
    {transaction.counterparty_iban && <p>IBAN: {formatIban(transaction.counterparty_iban)}</p>}
    <p>Verwendungszweck: <BreakableText>{transaction.purpose ?? "—"}</BreakableText></p>
  </div>;
}

function SuggestionDetails({ suggestion, unitNumbers }: { suggestion: BankMatchSuggestion; unitNumbers: Record<string, string> }) {
  return <div className="grid gap-2 [&>*]:!my-0">
    <strong><BreakableText>{suggestion.target_name}</BreakableText> · {CONFIDENCE_LABELS[suggestion.confidence]}</strong>
    <ul className="grid gap-2">{suggestion.lines.map((line, index) => <li key={index}>
      {BANK_PAYMENT_TYPE_LABELS[line.payment_type] ?? "—"} · {formatMonthYear(line.period_month, line.period_year)}{line.unit_id && unitNumbers[line.unit_id] ? <> · <BreakableText>{`Einheit ${unitNumbers[line.unit_id]}`}</BreakableText></> : ""} · {line.amount === null ? "Betrag festlegen" : <span className="amount">{money(line.amount)}</span>} (offen: <span className="amount">{money(line.open_amount)})</span>
    </li>)}</ul>
    <ul className="grid gap-2">{suggestion.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>
    {(suggestion.requires_review || suggestion.confidence === "LOW") && <p>Prüfung erforderlich – Beträge und Ziele vor dem Buchen prüfen.</p>}
    {cents(suggestion.unallocated_amount) !== 0n && <p>Nicht aufgeteilt: <span className="amount">{money(suggestion.unallocated_amount)}</span></p>}
  </div>;
}

interface SplitRow {
  key: number;
  payment_type: BankAssignmentLine["payment_type"];
  amount: string;
  period_year: string;
  period_month: string;
  targetKind: "lease" | "owner";
  target: string;
  /** The unit an owner line pays (#1124): undefined until chosen, then the unit id or "" for „Nicht angegeben“. */
  unit?: string;
  note: string;
  reserve_cost_entry_id?: string | null;
  reserve_register_entry_id?: string | null;
}
interface TargetData {
  leases: LeaseRecord[];
  owners: OwnerProfile[];
  tenants: TenantProfile[];
  persons: Person[];
  units: Unit[];
  ownership: OwnershipRecord[];
}
function SplitDialog({ transaction, account, busy, error, onClose, onReturnFocus, onSubmit }: {
  transaction: BankTransactionWithSuggestions;
  account: BankAccount | null;
  busy: boolean;
  error: string | null;
  onClose: () => void;
  onReturnFocus: () => void;
  onSubmit: (lines: BankAssignmentLine[] | string) => void;
}) {
  const outgoing = (cents(transaction.amount) ?? 0n) < 0n;
  const [mode, setMode] = useState<"cost" | "payment">(outgoing ? "cost" : "payment");
  const [costs, setCosts] = useState<CostEntry[] | null>(null);
  const [costError, setCostError] = useState<string | null>(null);
  const [costId, setCostId] = useState("");
  const [costRevision, setCostRevision] = useState(0);
  useEffect(() => {
    if (!account || mode !== "cost") return;
    let cancelled = false;
    listCostEntries({ property_id: account.property_id, status: "confirmed" })
      .then(items => {
        if (!cancelled) {
          setCosts(items.filter(item => item.property_id === account.property_id && item.status === "confirmed"
            && !item.superseded_by_id && item.bank_open_amount != null && (cents(item.bank_open_amount) ?? 0n) > 0n));
          setCostError(null);
        }
      }).catch(cause => { if (!cancelled) setCostError(errorMessage(cause)); });
    return () => { cancelled = true; };
  }, [account, mode, costRevision]);
  function row(key: number, line?: BankMatchLine): SplitRow {
    const [year, month] = transaction.value_date.split("-");
    const payment_type = line?.payment_type ?? "KALTMIETE";
    const targetKind = OWNER_TYPES.has(payment_type) ? "owner" : TENANT_TYPES.has(payment_type) ? "lease" : line?.owner_profile_id ? "owner" : "lease";
    return { key, payment_type, amount: amountInputValue(line?.amount),
      period_year: String(line?.period_year ?? year), period_month: String(line?.period_month ?? Number(month)),
      targetKind, target: (targetKind === "owner" ? line?.owner_profile_id : line?.lease_agreement_id) ?? "", note: "",
      ...(targetKind === "owner" && line?.unit_id ? { unit: line.unit_id } : {}) };
  }
  const [rows, setRows] = useState<SplitRow[]>(() => {
    const lines = transaction.suggestions?.length === 1 ? transaction.suggestions[0].lines : [];
    return lines.length > 0 ? lines.slice(0, 100).map((line, index) => row(index, line)) : [row(0)];
  });
  const [targets, setTargets] = useState<TargetData | null>(null);
  const [targetError, setTargetError] = useState<string | null>(null);
  const [validation, setValidation] = useState<{ message: string } | null>(null);
  const validationRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (validation) validationRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [validation]);
  const [targetRevision, setTargetRevision] = useState(0);
  useEffect(() => {
    if (!account || mode !== "payment") return;
    let cancelled = false;
    Promise.all([listUnits(account.property_id), listLeases(), listOwnerProfiles(), listTenantProfiles(), listPersons(), listOwnership()])
      .then(([units, leases, owners, tenants, persons, ownership]) => {
        if (cancelled) return;
        const scopedUnits = units.filter(unit => unit.property_id === account.property_id);
        const unitIds = new Set(scopedUnits.map(unit => unit.id));
        const scopedOwnership = ownership.filter(item => unitIds.has(item.unit_id) && !item.corrected_at);
        const ownerIds = new Set(scopedOwnership.map(item => item.owner_profile_id));
        setTargets({ units: scopedUnits, leases: leases.filter(lease => unitIds.has(lease.unit_id)), owners: owners.filter(owner => ownerIds.has(owner.id)), tenants, persons, ownership: scopedOwnership });
        setTargetError(null);
      }).catch(cause => { if (!cancelled) setTargetError(errorMessage(cause)); });
    return () => { cancelled = true; };
  }, [account, targetRevision, mode]);

  function name(personId?: string) {
    const person = targets?.persons.find(person => person.id === personId);
    return person ? person.company_name || [person.first_name, person.last_name].filter(Boolean).join(" ") : "Name nicht verfügbar";
  }
  function leaseLabel(lease: LeaseRecord) {
    return `${name(targets?.tenants.find(tenant => tenant.id === lease.tenant_profile_id)?.person_id)} · Einheit ${targets?.units.find(unit => unit.id === lease.unit_id)?.number} · ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : " (laufend)"}`;
  }
  function update(key: number, patch: Partial<SplitRow>) {
    setRows(current => current.map(item => item.key === key ? { ...item, ...patch } : item));
    setValidation(null);
  }
  function submit() {
    if (busy || !targets) return;
    const lines: BankAssignmentLine[] = [];
    for (const [index, item] of rows.entries()) {
      const amount = positiveAmount(splitInput(item.amount));
      if (amount === null) {
        setValidation({ message: `Betrag in Splitzeile ${index + 1}: Bitte einen positiven Betrag wie 2.250,00 eingeben (max. 12 Vorkommastellen und 2 Nachkommastellen).` });
        return;
      }
      const lease = item.targetKind === "lease" ? targets.leases.find(lease => lease.id === item.target) : undefined;
      const owner = item.targetKind === "owner" ? targets.owners.find(owner => owner.id === item.target) : undefined;
      const unit = owner ? chosenUnit(item.unit, unitsHeldBy(owner.id, account?.property_id, targets.units, targets.ownership)) : "";
      if (!/^\d{1,4}$/.test(item.period_year) || !/^\d{1,2}$/.test(item.period_month) || (item.payment_type !== "RUECKLAGENENTNAHME" && !lease && !owner)) {
        setValidation({ message: "Bitte Periode und ein gültiges Ziel im Bankobjekt angeben." });
        return;
      }
      const line: BankAssignmentLine = {
        payment_type: item.payment_type, amount, period_year: Number(item.period_year), period_month: Number(item.period_month),
        ...(item.payment_type === "RUECKLAGENENTNAHME" ? { reserve_cost_entry_id: item.reserve_cost_entry_id, reserve_register_entry_id: item.reserve_register_entry_id } : lease ? { lease_agreement_id: lease.id, tenant_profile_id: lease.tenant_profile_id } : { owner_profile_id: owner!.id, ...(unit ? { unit_id: unit } : {}) }),
        ...(item.note.trim() ? { note: item.note.trim() } : {}),
      };
      if (!validLine(line)) { setValidation({ message: "Bitte Zahlungstyp, Ziel und gültige Periode prüfen." }); return; }
      lines.push(line);
    }
    if (!coversTransaction(lines, transaction.amount)) { setValidation({ message: "Die Summe der positiven Splitbeträge muss den Umsatz vollständig abdecken." }); return; }
    setValidation(null);
    onSubmit(lines);
  }
  const total = cents(transaction.amount);
  const entered = rows.map(item => cents(splitInput(item.amount)));
  const remaining = total !== null && entered.every(amount => amount !== null)
    ? (total < 0n ? -total : total) - entered.reduce<bigint>((sum, amount) => sum + amount!, 0n) : null;
  const createsDraft = rows.some(item => item.payment_type === "RUECKLAGENENTNAHME" && (!item.reserve_cost_entry_id || !item.reserve_register_entry_id));
  const selectedCost = costs?.find(cost => cost.id === costId);
  const exceedsCost = selectedCost && total !== null && -total > cents(selectedCost.bank_open_amount!)!;

  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <DialogContent style={{ width: 'calc(100% - 16px)', maxWidth: '48rem', gridTemplateColumns: 'minmax(0, 1fr)' }} className="today bank-split-dialog" onCloseAutoFocus={event => { event.preventDefault(); onReturnFocus(); }} onEscapeKeyDown={event => { if (busy) event.preventDefault(); }} onPointerDownOutside={event => { if (busy) event.preventDefault(); }}>
      <DialogTitle>Umsatz aufteilen</DialogTitle>
      <DialogDescription><BreakableText>{transaction.counterparty_name ?? "Unbekannte Gegenpartei"}</BreakableText> · <span className="amount">{money(transaction.amount)}</span> · {outgoing ? "Ausgang" : "Eingang"}. {mode === "cost" ? "Ordnen Sie den vollständigen Umsatz einer bestehenden bestätigten Kostenposition zu. Teilzahlungen auf eine Kostenposition sind möglich." : "Splitbeträge immer positiv, z. B. 700,00."}</DialogDescription>
      <p className="today-muted">Bankkonto: <BreakableText>{account?.label ?? "Bankkonto wird geladen…"}</BreakableText> · Buchung: {date(transaction.booking_date)} · Wertstellung: {date(transaction.value_date)}</p>
      {outgoing && <div className="select-caption-grid form-grid min-w-0 [&>*]:!my-0"><label className="form-full-width min-w-0">Zuordnen als<Select className="min-w-0 w-full" aria-label="Zuordnen als" value={mode} disabled={busy} onChange={event => setMode(event.target.value as "cost" | "payment")}>
        <option value="cost">Bestehende Kostenposition</option><option value="payment">Zahlung (z. B. Erstattung oder Rücklagenentnahme)</option>
      </Select></label></div>}
      {mode === "cost" ? <form className="select-caption-grid form-grid min-w-0 !my-0 [&>*]:!my-0" id="split-cost" onSubmit={event => {
        event.preventDefault();
        if (!busy && selectedCost && !exceedsCost) onSubmit(selectedCost.id);
      }}>
        <label className="form-full-width min-w-0">Kostenposition<Select aria-label="Kostenposition" value={costId} disabled={busy || !costs} onChange={event => setCostId(event.target.value)}>
          <option value="">Kostenposition wählen</option>
          {costs?.map(cost => <option key={cost.id} value={cost.id}>{cost.document_number || `Rechnung vom ${date(cost.invoice_date)}`} · offen: {optionMoney(cost.bank_open_amount!)} · gesamt: {optionMoney(cost.gross_amount)}</option>)}
        </Select></label>
        {!costs && !costError && <p className="form-full-width">Lade Kostenpositionen…</p>}
        {costs?.length === 0 && <p className="form-full-width">Keine offenen bestätigten Kostenpositionen für dieses Objekt verfügbar.</p>}
        {selectedCost && <p className="form-full-width">Nach Zuordnung noch offen: <span className="amount">{money(decimal(cents(selectedCost.bank_open_amount!)! + total!))}</span></p>}
        {exceedsCost && <p role="alert" className="error-text form-full-width">Der Umsatz überschreitet den offenen Betrag der Kostenposition.</p>}
        {(error || costError) && <p role="alert" className="error-text form-full-width">{error || costError}</p>}
        <p className="form-full-width">Der Umsatz wird mit der bestehenden Kostenposition verknüpft.</p>
      </form> : <>
      {(transaction.suggestions ?? []).map((suggestion, index) => <div key={index} className="grid gap-2 [&>*]:!my-0">
        <SuggestionDetails suggestion={suggestion} unitNumbers={Object.fromEntries((targets?.units ?? []).map(unit => [unit.id, unit.number]))} />
        {transaction.suggestions.length > 1 && <button type="button" className="btn" disabled={busy} onClick={() => { setRows(suggestion.lines.length ? suggestion.lines.slice(0, 100).map((line, index) => row(index, line)) : [row(0)]); setValidation(null); }}>Vorschlag {index + 1} laden: <BreakableText>{suggestion.target_name}</BreakableText></button>}
      </div>)}
      {targetError && <ListState loading={false} error={targetError} retry={() => setTargetRevision(value => value + 1)} empty={null} />}
      {!targets && !targetError && <p>Lade Ziele…</p>}
      {validation && <p ref={validationRef} role="alert" className="error-text">{validation.message}</p>}
      {error && <Notice tone="error">{error}</Notice>}
      <form className="form-grid min-w-0 !my-0 [&>*]:!my-0" id="split-payment" onSubmit={event => { event.preventDefault(); submit(); }} noValidate>
        <fieldset className="contents min-w-0" disabled={busy || !targets}>
          {rows.map((item, index) => <fieldset key={item.key} className={`select-caption-grid card form-grid form-full-width min-w-0 [&>*]:!my-0 ${item.payment_type === 'RUECKLAGENENTNAHME' ? 'reserve-payment-form' : ''}`}>
            <legend>Splitzeile {index + 1}</legend>
            <label className="min-w-0">Zahlungstyp<Select aria-label="Zahlungstyp" value={item.payment_type} onChange={event => {
              const payment_type = event.target.value as BankAssignmentLine["payment_type"];
              const targetKind = OWNER_TYPES.has(payment_type) ? "owner" : TENANT_TYPES.has(payment_type) ? "lease" : item.targetKind;
              update(item.key, { payment_type, targetKind, target: targetKind === item.targetKind ? item.target : "", unit: targetKind === item.targetKind ? item.unit : undefined });
            }}>{Object.entries(BANK_PAYMENT_TYPE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</Select></label>
            <label className="min-w-0">Betrag (EUR)<input inputMode="decimal" placeholder="700,00" value={item.amount} onChange={event => update(item.key, { amount: event.target.value })} /></label>
            <label className="min-w-0">Periode Jahr<input type="number" min="1" max="9999" step="1" value={item.period_year} onChange={event => update(item.key, { period_year: event.target.value })} /></label>
            <MonthSelect label="Periode Monat" value={item.period_month} onChange={event => update(item.key, { period_month: event.target.value })} />
            {item.payment_type === "NACHZAHLUNG" && <label className="min-w-0">Zielart<Select aria-label="Zielart" value={item.targetKind} onChange={event => update(item.key, { targetKind: event.target.value as SplitRow["targetKind"], target: "", unit: undefined })}><option value="lease">Mietvertrag</option><option value="owner">Eigentümer</option></Select></label>}
            {item.payment_type === 'RUECKLAGENENTNAHME' ? <ReserveEvidenceFields propertyId={account?.property_id}
              cost={item.reserve_cost_entry_id || ''} register={item.reserve_register_entry_id || ''} required={false}
              onChange={(cost, register) => update(item.key, { reserve_cost_entry_id: cost || null, reserve_register_entry_id: register || null })} /> : item.targetKind === "lease" ? <label className="form-full-width min-w-0">Mietvertrag<Select aria-label="Mietvertrag" value={item.target} onChange={event => update(item.key, { target: event.target.value })}>
              <option value="">Mietvertrag wählen</option>
              {targets?.leases.map(lease => <option key={lease.id} value={lease.id}>{leaseLabel(lease)}</option>)}
            </Select></label> : <label className="form-full-width min-w-0">Eigentümer<Select aria-label="Eigentümer" value={item.target} onChange={event => update(item.key, { target: event.target.value, unit: undefined })}>
              <option value="">Eigentümer wählen</option>
              {targets?.owners.map(owner => <option key={owner.id} value={owner.id}>{name(owner.person_id)} · Einheit {targets.ownership.filter(record => record.owner_profile_id === owner.id).map(record => targets.units.find(unit => unit.id === record.unit_id)?.number).join(", ")}</option>)}
            </Select></label>}
            {item.payment_type !== 'RUECKLAGENENTNAHME' && item.targetKind === "lease" && targets?.leases.filter(lease => lease.id === item.target).map(lease => <p key={lease.id} className="form-full-width today-muted bank-selected-target"><BreakableText>{leaseLabel(lease)}</BreakableText></p>)}
            {item.payment_type !== 'RUECKLAGENENTNAHME' && item.targetKind === "owner" && (() => {
              const held = unitsHeldBy(item.target, account?.property_id, targets?.units ?? [], targets?.ownership ?? []);
              return <PaymentUnitSelect className="form-full-width min-w-0" units={held} value={chosenUnit(item.unit, held)}
                onChange={unit => update(item.key, { unit })} />;
            })()}
            <label className="form-full-width min-w-0">Notiz<input maxLength={500} value={item.note} onChange={event => update(item.key, { note: event.target.value })} /></label>
            <div className="form-actions form-full-width !my-0 [&>*]:!my-0"><button type="button" className="btn" disabled={rows.length <= 1} onClick={() => { setRows(current => current.filter(other => other.key !== item.key)); setValidation(null); }}>Zeile entfernen</button></div>
          </fieldset>)}
          <div className="form-actions form-full-width !my-0 [&>*]:!my-0">
            <button type="button" className="btn" disabled={rows.length >= 100} onClick={() => setRows(current => [...current, row(Math.max(...current.map(item => item.key)) + 1)])}>Zeile hinzufügen</button>
          </div>
          <p className="form-full-width">Restbetrag: {remaining === null ? "Beträge eingeben" : <span className="amount">{money(decimal(remaining))}</span>}</p>
        </fieldset>
        <p className="form-full-width">{createsDraft ? "Rücklagenentnahmen ohne Belege werden als Entwurf übernommen; weitere Zahlungen werden gebucht." : "Die oben erfassten Zahlungen werden gebucht und der Umsatz wird zugeordnet."}</p>
      </form>
      </>}
      <DialogFooter>
        {mode === "cost" ? <>
          <button type="submit" form="split-cost" className="btn btn--primary" disabled={busy || !selectedCost || Boolean(exceedsCost)}>{busy ? "Bitte warten…" : "Kostenposition zuordnen"}</button>
          <button type="button" className="btn" disabled={busy} onClick={() => { setCostId(""); setCostRevision(value => value + 1); }}>Kostenpositionen neu laden</button>
        </> : <button type="submit" form="split-payment" className="btn btn--primary" disabled={busy || !targets}>{busy ? "Bitte warten…" : createsDraft ? "Als Entwurf übernehmen" : "Zuordnung buchen"}</button>}
        <button type="button" className="btn" disabled={busy} onClick={onClose}>Abbrechen</button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
