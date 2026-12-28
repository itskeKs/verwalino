import { useConfirm } from "../components/ui/useConfirm";
import { DataTable } from "../components/ui/table";
import { distributionLabel } from "../lib/domainLabels";
import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { headerRow, keyTerm, keyValue } from "../lib/utils";
import { Select } from "../components/ui/select";
import { ReserveLedgerPanel } from "../components/ReserveLedgerPanel";
import { WegDraftDelete } from "../components/WegDraftDelete";
import { FinancialCoverageReview } from "../components/FinancialCoverageReview";
import { FinancialCorrectionControls, PlanSuccessorSelector } from "../components/FinancialCorrectionControls";
import { placementRefusal } from "../lib/correctionDraft";
import { CorrectionDraftLink } from "../components/CorrectionDraftLink";
import { correctionDraftRefusal } from "../lib/correctionDraft";
/**
 * WEG-Jahresabrechnung detail (M4): reserve inputs, compute, finalize, PDF.
 * Per-owner breakdown with Abrechnungsspitze (Ist - Soll, WEMoG) highlighted.
 */
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { WegActionStep, WegSettlementContext } from "../components/WegSettlementContext";
import { canWriteWegStatement, wegSettlementContext, wegOwnerName, wegStatus, wegSelections, wegSelectionKey, wegReviewStorageKey, storeWegSelection, savedWegSelection, wegAccessDenied, wegReviewError } from "../lib/wegSettlementContext";
import "./SettlementJourney.css";
import "./WegSettlementJourney.css";
import {
  getWegRun,
  getWegInputOwners,
  computeWegRun,
  finalizeWegRun,
  wegRunPdfUrl,
  listProperties,
  listBankAccounts,
  listOwnerProfiles,
  listPersons,
  derivePaidAdvances,
  linkWegRunResolution,
  listMeetings,
  listRegisterEntries,
  listAgendaItems,
  listResolutions,
} from "../api/endpoints";
import type { WegRun, WegLine, WegComputeRequest, WegOwnerBalance, WegOwnerLateBooking, WegOwnerRefundTakeBack, WegOwnerTakeBack, WegOwnerUnitSpitze, Property, OwnerProfile, Person, BankAccount, CostPaymentBlocker, CostPaymentIn } from "../api/types";
import { WegCostPayments } from "../components/WegCostPayments";
import { costPaymentBlockers, type CostPaymentChoice } from "../lib/costPayments";
import { ApiError } from "../api/client";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { amountInputValue, amountReader } from "../lib/germanAmount";
import { directedAmount } from "../lib/directedAmount";
import { BreakableText } from "../components/ui/BreakableText";

const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };
const eur = (value: string) => formatMoney(centsFromDecimal(value));

/** Component-wise >= for "m<major>.<minor>.<patch>" engine versions; a missing or unparseable one is older than any floor. */
function engineVersionAtLeast(version: string | null | undefined, floor: string): boolean {
  const parts = (text: string) => text.replace(/^m/, "").split(".").map(Number);
  const have = parts(version ?? "");
  const need = parts(floor);
  if (have.some(Number.isNaN)) return false;
  for (let i = 0; i < Math.max(have.length, need.length); i += 1) {
    const diff = (have[i] ?? 0) - (need[i] ?? 0);
    if (diff !== 0) return diff > 0;
  }
  return true;
}

/** „beschlossen am <Tag des Beschlusses>“ only with a linked resolution (#900), otherwise provisional. */
function spitzeStatus(resolvedOn: string | null | undefined): string {
  return resolvedOn ? `beschlossen am ${formatDate(resolvedOn)}` : "vorläufig";
}

/** The rows of an owner's Hausgeld-Abgleich as label and shown amount: a balance, the Abrechnungsspitze and the Zahlbetrag have a
 * direction and read as word and unsigned amount (#1401), the Soll and gezahlt figures are plain amounts. */
function balanceRows(o: WegOwnerBalance, resolvedOn: string | null | undefined, selected: boolean): [string, string][] {
  const levy: [string, string][] = o.levy_soll != null && o.levy_paid != null && o.levy_balance != null
    ? [["Sonderumlage-Soll", eur(o.levy_soll)], ["Sonderumlage gezahlt", eur(o.levy_paid)], ["Rückstand / Guthaben aus Sonderumlage", directedAmount(o.levy_balance, "Rückstand")]]
    : [];
  // Per unit (#899) the Spitze of each unit has its own block; here only the sum the owner received, and only an owner who received one.
  const spitze: [string, string][] = o.units == null
    ? [[`Abrechnungsspitze (${spitzeStatus(resolvedOn)}, § 28 Abs. 2 WEG)`, directedAmount(o.abrechnungsspitze)]]
    : o.units.length > 0 ? [[`Abrechnungsspitze erhalten (${spitzeStatus(resolvedOn)})`, directedAmount(o.abrechnungsspitze)]] : [];
  // An owner of the day of the resolution who owned no unit in the statement period has no Hausgeld figure of it (#901).
  const hausgeld: [string, string][] = o.plan_soll != null && o.paid != null && o.account_balance != null
    ? [[selected ? "Hausgeld-Soll des Eigentümers laut Wirtschaftsplan" : "Hausgeld-Soll laut Wirtschaftsplan", eur(o.plan_soll)],
      [selected ? "Hausgeld des Eigentümers gezahlt" : "Hausgeld gezahlt", eur(o.paid)],
      [selected ? "Saldo aus Hausgeld des Eigentümers" : "Rückstand / Guthaben aus Hausgeld", directedAmount(o.account_balance, "Rückstand")]]
    : [];
  return [
    ...spitze,
    ...hausgeld,
    ...levy,
    [selected ? "Zahlbetrag des Eigentümers" : "Zahlbetrag", directedAmount(o.payment_amount, "Zahlung")],
  ];
}

/** The cue of the Abrechnungsspitze: an amount the owner owes reads in the destructive token, a credit in the success token. */
const spitzeTone = (amount: string) => Number(amount) > 0 ? "weg-amount--owed" : Number(amount) < 0 ? "weg-amount--credit" : undefined;

const PAYMENT_TYPE_NAMES: Record<WegOwnerTakeBack["payment_type"], string> = {
  HAUSGELD_VORSCHUSS: "Hausgeld", RUECKLAGENANTEIL: "Rücklagenanteil", SONDERZAHLUNG: "Sonderumlage",
};

/** „A“, „A und B“, „A, B und C“. */
const listed = (items: string[]) => items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} und ${items[items.length - 1]}`;

/** The credits of earlier statements that Stornos booked in this period took back, each with the statements that credited it (#1121). */
function TakeBacks({ takebacks }: { takebacks: WegOwnerTakeBack[] }) {
  return (
    <>
      <p>Zurückgenommene Gutschriften: Eine Zahlung, die eine abgeschlossene Abrechnung gutgeschrieben hat und die danach storniert wurde, mindert die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.</p>
      <ul>
        {takebacks.map((t, i) => {
          const periods = t.credited.map(c => `${formatDate(c.start)} bis ${formatDate(c.end)}`);
          const credited = periods.length === 0 ? "" : `: gutgeschrieben in ${periods.length === 1 ? "der Abrechnung" : "den Abrechnungen"} ${listed(periods)}`;
          return <li key={i}>{PAYMENT_TYPE_NAMES[t.payment_type]}, Zahlung vom {formatDate(t.value_date)}{credited}, storniert am {formatDate(t.reversed_on)}, zurückgenommen {eur(t.amount)}</li>;
        })}
      </ul>
    </>
  );
}

/** The refunds a Storno of this period gave back, one line each (#1260); the paragraph mirrors the one of the credits taken back. */
function RefundTakeBacks({ refunds }: { refunds: WegOwnerRefundTakeBack[] }) {
  return (
    <>
      <p>Zurückgenommene Rückzahlungen: Eine Rückzahlung, die eine abgeschlossene Abrechnung belastet hat und die danach storniert wurde, erhöht die Abrechnung des Zeitraums, in dem das Storno gebucht wurde (Buchungsdatum). Die abgeschlossene Abrechnung bleibt unverändert.</p>
      <ul>
        {refunds.map((r, i) => (
          <li key={i}>{PAYMENT_TYPE_NAMES[r.payment_type]}, Rückzahlung vom {formatDate(r.value_date)}, storniert am {formatDate(r.reversed_on)}, wieder gutgeschrieben {eur(r.amount)}</li>
        ))}
      </ul>
    </>
  );
}

/** A late refund has a direction, and its line names it („Rückzahlung vom …“): the amount is unsigned (#1401). */
const lateAmount = (amount: string) => {
  const cents = centsFromDecimal(amount);
  return formatMoney(cents < 0n ? -cents : cents);
};

/** The payments this statement counts for a year that was already closed, each with the statement that closed it (#1122). The amount is
 * what this statement counts of the payment: all of it, or the part that the closed statement does not hold; a refund (#1260) is negative. */
function LateBookings({ lateBookings }: { lateBookings: WegOwnerLateBooking[] }) {
  return (
    <>
      <p>Nachträglich gebuchte Zahlungen: Soweit eine Zahlung in der abgeschlossenen Abrechnung ihres Jahres nicht enthalten ist, zählt sie einmal in dieser Abrechnung; die abgeschlossene Abrechnung bleibt unverändert.</p>
      <ul>
        {lateBookings.map((b, i) => (
          <li key={i}>{PAYMENT_TYPE_NAMES[b.payment_type]}, {centsFromDecimal(b.amount) < 0n ? "Rückzahlung" : "Zahlung"} vom {formatDate(b.value_date)}{b.closed ? ` (Abrechnung ${formatDate(b.closed.start)} bis ${formatDate(b.closed.end)} bereits abgeschlossen)` : ""}: {lateAmount(b.amount)}</li>
        ))}
      </ul>
    </>
  );
}

/** The Abrechnungsspitze of one unit, apart from the owner's Hausgeld block (#899): one amount for the owners on the key date. */
function UnitSpitzeBlock({ unit, resolvedOn }: { unit: WegOwnerUnitSpitze; resolvedOn: string | null | undefined }) {
  const rows: [string, string][] = [["Kosten der Einheit (Ist)", eur(unit.cost_total)]];
  if (Number(unit.plan_reserve_soll) !== 0) rows.push(["zuzüglich Rücklagenzuführung laut Wirtschaftsplan (Soll)", eur(unit.plan_reserve_soll)]);
  rows.push(["abzüglich Hausgeld-Soll der Einheit laut Wirtschaftsplan", eur(unit.plan_advance)]);
  if (Number(unit.levy_soll) !== 0) rows.push(["abzüglich Sonderumlage-Soll der Einheit", eur(unit.levy_soll)]);
  rows.push([`Abrechnungsspitze der Einheit (${spitzeStatus(resolvedOn)})`, directedAmount(unit.abrechnungsspitze)]);
  if (Number(unit.amount) !== Number(unit.abrechnungsspitze)) rows.push([`Ihr Anteil an der Abrechnungsspitze (${spitzeStatus(resolvedOn)})`, directedAmount(unit.amount)]);
  return (
    <section className="weg-owner-balance" aria-label={`Abrechnungsspitze Einheit ${unit.unit_number}`}>
      <h4>Einheit <BreakableText>{unit.unit_number}</BreakableText>: Eigentümer am {formatDate(unit.key_date)}</h4>
      <dl>
        {rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
    </section>
  );
}

interface ResolutionChoice { id: string; label: string }

/**
 * The accepted resolution of the owners' meeting that resolved the Abrechnungsspitze (#900): linked once to the
 * finalized statement, chosen among the property's accepted resolutions like on the special levy page.
 */
function StatementResolution({ run, disabled, canWrite, onLink }: { run: WegRun; disabled: boolean; canWrite: boolean; onLink: (resolutionId: string) => void }) {
  const [choices, setChoices] = useState<ResolutionChoice[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selected, setSelected] = useState("");
  const linked = !!run.resolution_date;
  useEffect(() => {
    if (linked || !canWrite) return;
    let current = true;
    Promise.all([listMeetings(run.property_id), listRegisterEntries(run.property_id)]).then(async ([meetings, entries]) => {
      const perMeeting = await Promise.all(meetings.map(async meeting => {
        const [items, resolutions] = await Promise.all([listAgendaItems(meeting.id), listResolutions(meeting.id)]);
        // Only a resolution whose day is settled: entered in the Beschluss-Sammlung, or of a meeting that was held.
        return resolutions.filter(resolution => resolution.result === "ANGENOMMEN"
          && (meeting.status === "HELD" || entries.some(entry => entry.resolution_id === resolution.id))).map(resolution => {
          // The day of the resolution: its Beschluss-Sammlung entry, else its meeting (owner decision on #900).
          const date = entries.find(entry => entry.resolution_id === resolution.id)?.resolution_date ?? meeting.meeting_date;
          const top = items.find(item => item.id === resolution.agenda_item_id)?.item_number ?? null;
          return { id: resolution.id, label: `${formatDate(date)} · ${top === null ? "ohne TOP" : `TOP ${top}`} · ${resolution.wording}` };
        });
      }));
      if (current) { setChoices(perMeeting.flat()); setLoadError(null); }
    }).catch(err => { if (current) { setChoices([]); setLoadError(wegReviewError(err, "Beschlüsse konnten nicht geladen werden. Bitte erneut laden.")); } });
    return () => { current = false; };
  }, [run.property_id, linked, canWrite]);
  return (
    <section id="weg-resolution" tabIndex={-1} className="card grid gap-4 weg-resolution [&>*]:!my-0" aria-label="Beschluss der Eigentümerversammlung">
      <h2>Beschluss der Eigentümerversammlung</h2>
      {linked ? <p>Die Abrechnungsspitze ist am {formatDate(run.resolution_date!)} beschlossen.</p> : <>
        <p>Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.</p>
        {canWrite && <>
        {loadError && <Notice tone="error">{loadError} Bitte laden Sie die Abrechnung erneut.</Notice>}
        {choices?.length === 0 && !loadError && <div className="grid gap-2">
          <p>Es gibt noch keinen angenommenen Beschluss. Bitte erfassen Sie zuerst einen Beschluss der Eigentümerversammlung.</p>
          <p><Link className="link underline" to="/versammlungen">Zu den Versammlungen</Link></p>
        </div>}
        <label className="select-caption-stack">Beschluss einmalig zuordnen
          <Select className="w-full min-w-0" value={selected} disabled={disabled || choices === null}
            onChange={event => setSelected(event.target.value)}>
            <option value="">Angenommenen Beschluss wählen</option>
            {(choices ?? []).map(choice => <option key={choice.id} value={choice.id}>{choice.label}</option>)}
          </Select>
        </label>
        <p className="muted">Der Beschlussbezug wird einmalig festgeschrieben. Die Kosten der Abrechnung und die Prüfsumme bleiben unverändert. {run.owner_results?.some(owner => owner.units != null) && "Die Abrechnungsspitze der Einheit bleibt unverändert und wird den Eigentümern am Tag des Beschlusses zugeordnet."}</p>
        <div className="actions"><button className="btn" disabled={disabled || !selected} onClick={() => onLink(selected)}>Beschluss zuordnen</button></div>
        </>}
      </>}
    </section>
  );
}

const LINE_LABELS: Record<string, string> = {
  OWNER_COST_TOTAL: "Summe Ist-Kosten (Ihr Anteil)",
  PLAN_ADVANCE: "Soll-Vorschüsse (Wirtschaftsplan)",
  ABRECHNUNGSSPITZE: "Abrechnungsspitze",
  RESERVE_SOLL: "Rücklagenzuführung laut Wirtschaftsplan (Soll)",
  RESERVE_CONTRIBUTION: "Zuführung Erhaltungsrücklage",
};

export function WegSettlementDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const { session } = useAuth();
  const key = wegReviewStorageKey(runId, session);
  return <WegSettlementDetail key={key} runId={runId} storageKey={key} role={session?.role} />;
}

function WegSettlementDetail({ runId, storageKey, role }: { runId?: string; storageKey: string; role?: string }) {
  const confirm = useConfirm();
  const canWrite = canWriteWegStatement(role);
  const [selectionKey, setSelectionKey] = useState<string | null>(null);
  const [evidence, setEvidence] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const reviewHeading = useRef<HTMLHeadingElement>(null);
  const evidenceHeading = useRef<HTMLHeadingElement>(null);
  const evidenceButton = useRef<HTMLButtonElement>(null);
  const openers = useRef(new Map<string, HTMLButtonElement>());
  const pendingFocus = useRef<"heading" | "review" | "evidence" | "evidenceButton" | string | null>(null);

  function choose(key: string) {
    setSelectionKey(key); storeWegSelection(storageKey, key); setEvidence(false); pendingFocus.current = "review";
    if (selectionKey === key && !evidence) { reviewHeading.current?.focus(); pendingFocus.current = null; }
  }
  function returnToSelection() {
    pendingFocus.current = selectionKey;
    setSelectionKey(null); storeWegSelection(storageKey, null); setEvidence(false);
  }
  function openEvidence() { pendingFocus.current = "evidence"; setEvidence(true); }
  function closeEvidence() { pendingFocus.current = "evidenceButton"; setEvidence(false); }

  const [run, setRun] = useState<WegRun | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [paidOwners, setPaidOwners] = useState<string[]>([]);
  const [paidValues, setPaidValues] = useState<Record<string, string>>({});
  // The costs whose payment is unknown (#903) with what the manager declared for each, and the accounts to declare from.
  const [costBlockers, setCostBlockers] = useState<CostPaymentBlocker[]>([]);
  const [costChoices, setCostChoices] = useState<Record<string, CostPaymentChoice>>({});
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [opening, setOpening] = useState("");
  const [currentOpening, setCurrentOpening] = useState<string | null>(null);
  const [reserveReason, setReserveReason] = useState("");
  const [ledgerVersion, setLedgerVersion] = useState(0);
  const [ledgerRefresh, setLedgerRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const actionErrorCard = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!loading && actionError) {
      actionErrorCard.current?.focus({ preventScroll: true });
      actionErrorCard.current?.scrollIntoView?.({ block: "nearest" });
    }
  }, [actionError, loading]);
  const [actionErrorCode, setActionErrorCode] = useState<string | null>(null);
  // The draft that a refused finalization (#1117) or placement (#1118) names; shown only while its refusal text is the one on the page.
  const [correctionDraft, setCorrectionDraft] = useState<{ message: string; id: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [planBusy, setPlanBusy] = useState(false);
  const [generation, setGeneration] = useState(0);
  const pageGeneration = useRef(0);

  const selections = run ? wegSelections(run) : [];
  const selected = selections.find(item => wegSelectionKey(item) === selectionKey) ?? null;
  const context = wegSettlementContext(run, properties, selected, ownerProfiles, persons);
  const ownerScope = selected && run?.owner_results?.some(owner => owner.owner_profile_id === selected.ownerId) ? ` · ${context.owner} · alle Einheiten` : "";
  useLayoutEffect(() => {
    if (!pendingFocus.current || !run) return;
    const target = pendingFocus.current;
    const element = target === "heading" ? heading.current : target === "review" ? reviewHeading.current
      : target === "evidence" ? evidenceHeading.current : target === "evidenceButton" ? evidenceButton.current : openers.current.get(target);
    (element ?? heading.current)?.focus();
    pendingFocus.current = null;
  }, [run, selectionKey, evidence]);

  const isDraft = run?.status === "draft";
  const isFinalized = run?.status === "finalized";

  useEffect(() => {
    if (!runId) return;
    let active = true;
    pageGeneration.current += 1; setBusy(false);
    setLoading(true); setError(null); setActionError(null);
    setPaidOwners([]); setPaidValues({}); setOpening(''); setReserveReason('');
    setCostBlockers([]); setCostChoices({}); setAccounts([]);
    const runRequest = getWegRun(runId).catch(err => {
      if (active && wegAccessDenied(err)) {
        setSelectionKey(null); storeWegSelection(storageKey, null); setEvidence(false); setRun(null);
      }
      throw err;
    });
    Promise.all([runRequest, listProperties(), listOwnerProfiles(), listPersons()])
      .then(async ([r, pr, op, per]) => {
        if (!active) return;
        let inputOwners: unknown = [];
        let refusal: ReturnType<typeof placementRefusal> = null;
        if (r.status === "draft" && canWrite) {
          // The roster reads the payment placement, which refuses a statement that cannot be built on an older one (#1118): the
          // draft still opens, with the refusal where the calculation shows it, so that it can be deleted or given its Datengrundlage.
          try { inputOwners = await getWegInputOwners(runId); } catch (err) { refusal = placementRefusal(err); if (!refusal) throw err; }
        }
        if (!active) return;
        if (!Array.isArray(inputOwners) || !inputOwners.every((id: unknown) => typeof id === "string")) {
          setRun(null);
          setError("Eigentümerliste hat ein ungültiges Format. Bitte erneut laden.");
          return;
        }
        setRun(r); setProperties(pr); setOwnerProfiles(op); setPersons(per);
        const saved = savedWegSelection(r, storageKey);
        setSelectionKey(saved ? wegSelectionKey(saved) : null);
        if (!saved) storeWegSelection(storageKey, null);
        setPaidOwners(inputOwners);
        if (refusal) { setActionError(refusal.message); setCorrectionDraft(refusal.draftId ? { message: refusal.message, id: refusal.draftId } : null); }
      })
      .catch((err) => { if (active) {
        if (err instanceof ApiError && err.status === 401) {
          setSelectionKey(null); storeWegSelection(storageKey, null); setEvidence(false); setRun(null);
        }
        setError(wegReviewError(err, "WEG-Abrechnung konnte nicht geladen werden.", "WEG-Abrechnung nicht gefunden."));
      } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; pageGeneration.current += 1; };
  // The keyed parent remounts this component on a change of identity or run.
  }, [runId, generation, canWrite, storageKey]);

  function ownerName(opId: string | null): string {
    return wegOwnerName(opId, ownerProfiles, persons);
  }

  /** The request of the form and the first amount that is no amount; nothing is sent while there is one. */
  function build() {
    const amounts = amountReader();
    const costPayments: CostPaymentIn[] = [];
    let costRefusal: { message: string } | null = null;
    for (const cost of costBlockers) {
      const choice = costChoices[cost.cost_entry_id];
      if (choice?.state === "unpaid") costPayments.push({ cost_entry_id: cost.cost_entry_id, paid_on: null, bank_account_id: null });
      else if (choice?.state === "paid" && choice.date && choice.account) costPayments.push({ cost_entry_id: cost.cost_entry_id, paid_on: choice.date, bank_account_id: choice.account });
      else if (choice?.state === "paid") costRefusal ??= { message: `${cost.label}: Bitte geben Sie das Zahlungsdatum und das Gemeinschaftskonto der Zahlung an.` };
    }
    const request: WegComputeRequest = {
      reserve_opening_balance: amounts.optional("Rücklagen-Anfangsbestand", opening, null),
      reserve_override_reason: reserveReason,
      paid_advances: paidOwners.map((id) => ({ owner_profile_id: id, paid_total: amounts.optional(paidLabel(id), paidValues[id] ?? "", "") })),
      ...(costPayments.length > 0 ? { cost_payments: costPayments } : {}),
    };
    return { request, refusal: amounts.refusal ?? costRefusal };
  }
  const paidLabel = (id: string) => `Tatsächlich gezahltes Hausgeld · ${ownerName(id)}`;

  function send(call: (runId: string, request: WegComputeRequest) => Promise<WegRun>) {
    const { request, refusal } = build();
    if (refusal) {
      setActionError(refusal.message); setActionErrorCode(null);
      if (actionError === refusal.message) {
        actionErrorCard.current?.focus({ preventScroll: true });
        actionErrorCard.current?.scrollIntoView?.({ block: "nearest" });
      }
    }
    else if (runId) void run_(() => call(runId, request));
  }

  async function run_(fn: () => Promise<WegRun>, loadsRun = false) {
    const current = pageGeneration.current;
    setBusy(true);
    setActionError(null); setActionErrorCode(null);
    try {
      const result = await fn();
      if (pageGeneration.current === current) {
        pendingFocus.current = selected ? "review" : "heading";
        if (selectionKey && !wegSelections(result).some(item => wegSelectionKey(item) === selectionKey)) {
          setSelectionKey(null); storeWegSelection(storageKey, null);
        }
        setEvidence(false); setRun(result); setLedgerRefresh(v => v + 1);
      }
    } catch (err) {
      if (pageGeneration.current === current) {
        if ((loadsRun && wegAccessDenied(err)) || (err instanceof ApiError && err.status === 401)) {
          storeWegSelection(storageKey, null); setSelectionKey(null); setEvidence(false); setRun(null);
          setError(wegReviewError(err, "WEG-Abrechnung konnte nicht geladen werden.", "WEG-Abrechnung nicht gefunden."));
          return;
        }
        setActionError(wegReviewError(err, "Aktion fehlgeschlagen. Bitte erneut versuchen."));
        setActionErrorCode(err instanceof ApiError ? err.code ?? null : null);
        setCorrectionDraft(correctionDraftRefusal(err));
        if (err instanceof ApiError) noteCostPayments(err);
        const refused = placementRefusal(err);
        if (refused?.draftId) setCorrectionDraft({ message: refused.message, id: refused.draftId });
      }
    } finally {
      if (pageGeneration.current === current) setBusy(false);
    }
  }

  /** A refusal that names costs without a payment opens the declaration for them; one that says a declaration is moot closes it (#903). */
  function noteCostPayments(err: ApiError) {
    const named = costPaymentBlockers(err.payload);
    if (named.length > 0) {
      setCostBlockers(previous => [...previous.filter(cost => !named.some(item => item.cost_entry_id === cost.cost_entry_id)), ...named]);
      if (accounts.length === 0 && run) {
        void listBankAccounts(run.property_id).then(list => setAccounts(list.filter(account => account.account_type !== "KAUTION")), () => undefined);
      }
    }
    const moot = (err.payload as { cost_entry_id?: unknown } | undefined)?.cost_entry_id;
    if (err.code === "weg_cost_payment_not_declarable" && typeof moot === "string") {
      setCostBlockers(previous => previous.filter(cost => cost.cost_entry_id !== moot));
      setCostChoices(previous => Object.fromEntries(Object.entries(previous).filter(([id]) => id !== moot)));
    }
  }

  async function handleFinalize() {
    if (build().refusal || await confirm({
      title: "WEG-Jahresabrechnung finalisieren?",
      description: "Danach unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.",
      action: "Finalisieren",
      destructive: true,
    })) send(finalizeWegRun);
  }

  async function handleTakePaidAdvances() {
    if (!runId) return;
    try {
      const result = await derivePaidAdvances(runId);
      // Map owner_profile_id -> paid_total as Decimal string
      const newValues: Record<string, string> = {};
      for (const item of result) {
        newValues[item.owner_profile_id] = amountInputValue(item.paid_total);
      }
      setPaidValues((prev) => ({ ...prev, ...newValues }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        storeWegSelection(storageKey, null); setSelectionKey(null); setEvidence(false); setRun(null);
        setError(wegReviewError(err, "WEG-Abrechnung konnte nicht geladen werden."));
      } else {
        setActionError(wegReviewError(err, "Zahlenstand konnte nicht geladen werden. Bitte erneut versuchen."));
        setActionErrorCode(null);
      }
    }
  }

  if (loading || error || !run) return <div className="weg-page grid gap-6 weg-settlement-journey [&>*]:!my-0">
    <Link to="/weg-abrechnungen" className="list-back-link link">&larr; Alle WEG-Abrechnungen</Link>
    <div className={headerRow}><h1>WEG-Jahresabrechnung</h1></div>
    <WegSettlementContext context={context} status={loading ? "Lade…" : "Nicht verfügbar"} />
    <ListState loading={loading} error={loading ? null : error ?? "WEG-Abrechnung nicht gefunden."} retry={() => setGeneration(value => value + 1)} empty={null} />
  </div>;
  const editor = build();

  // From engine m4.12.0 the statement counts a payment in the year it was received (Wertstellung), not by its assigned month.
  const byValueDate = engineVersionAtLeast(run.engine_version, "m4.12.0");

  // Group lines by owner; an owner of the day of the resolution who owned no unit in the period has no line (#901).
  const ownerIds = Array.from(new Set([...run.lines.map((l) => l.addressee_owner_profile_id ?? "—"),
    ...(run.owner_results ?? []).map(o => o.owner_profile_id)]));
  // From the link on, the Spitze of each unit goes to the owners of the day of the resolution (#901): the units name that day.
  const onTheDay = run.resolution_date != null
    && (run.owner_results ?? []).some(o => o.units?.some(u => u.key_date === run.resolution_date));

  function ownerLines(oid: string): WegLine[] {
    return run!.lines.filter((l) => (l.addressee_owner_profile_id ?? "—") === oid);
  }
  // From engine m4.14.0 an owner without a cost line (a former owner of the unit) bears no cost: no table of zeros (#899).
  function ownerBearsNoCost(oid: string): boolean {
    const units = run!.owner_results?.find(o => o.owner_profile_id === oid)?.units;
    return units != null && !ownerLines(oid).some(l => l.line_type === "COST" || l.line_type === "RESERVE_CONTRIBUTION");
  }
  return (
    <div className="weg-page grid gap-6 weg-settlement-journey [&>*]:!my-0">
      <p>
        <Link to="/weg-abrechnungen" className="list-back-link link">&larr; Alle WEG-Abrechnungen</Link>
      </p>
      <div className={headerRow}>
        <h1 ref={heading} tabIndex={-1}>
          WEG-Jahresabrechnung{" "}
          <span className={`badge weg-status ${STATUS_CSS[run.status] ?? ""}`}>
            {wegStatus(run)}
          </span>
        </h1>
        {isFinalized && (
          <div className="actions">
            <button className="btn btn--primary" onClick={() => runId && window.open(wegRunPdfUrl(runId), "_blank")}>PDF herunterladen</button>
          </div>
        )}
      </div>

      <WegSettlementContext context={context} status={wegStatus(run)} />
      {isDraft && <p className="settlement-state">{run.lines.length > 0 ? "Die gespeicherte Berechnung steht zur Prüfung bereit." : "Eine Berechnung steht noch aus."}</p>}
      {isFinalized && !run.resolution_date && <section className="settlement-state grid gap-2" aria-label="Beschlussstatus">
        <p>Noch kein Beschluss zugeordnet; die Abrechnungsspitze ist vorläufig.</p>
        {canWrite && <p><a className="link underline" href="#weg-resolution">Zum Beschluss</a></p>}
      </section>}
      <p>Die Prüfung der Einzelabrechnung ändert keine gebuchten Zahlungen.</p>
      {actionError && (
        <div ref={actionErrorCard} tabIndex={-1} className="weg-action-error">
          <Notice tone="error">
            <strong>Fehler:</strong> {actionError}
            {correctionDraft && correctionDraft.message === actionError && <CorrectionDraftLink draftId={correctionDraft.id} />}
            <WegActionStep code={actionErrorCode} role={role} />
          </Notice>
        </div>
      )}
      {run.lines.length === 0 ? (
        <div className="card grid gap-4 [&>*]:!my-0"><ListState flush loading={false} error={null} empty={canWrite ? "Noch nicht berechnet. Klicken Sie „Berechnen“." : "Noch nicht berechnet. Bitte lassen Sie die Abrechnung berechnen."} /></div>
      ) : (<div className="weg-review" data-selected={!!selected}>
        <section className="card grid gap-2 weg-unit-list [&>*]:!my-0" aria-label="Einzelabrechnungen">
          <h2>Einzelabrechnungen</h2>
          {selections.map(item => {
            const key = wegSelectionKey(item);
            const name = ownerName(item.ownerId === "—" ? null : item.ownerId);
            const unit = item.unit ? `Einheit ${item.unit}` : null;
            return <div key={key} className="grid min-w-0 gap-4 [&>*]:!my-0">
              {item.ownerId !== "—" && <div className="min-w-0"><BreakableText>{name}</BreakableText></div>}
              <div className="actions">
                <button ref={element => { if (element) openers.current.set(key, element); else openers.current.delete(key); }}
                  className="btn" aria-label={unit ? `${unit} · ${name}` : name} aria-pressed={key === selectionKey} onClick={() => choose(key)}>
                  <span><BreakableText>{unit ?? (item.ownerId === "—" ? name : "Einzelabrechnung")}</BreakableText></span>
                </button>
              </div>
            </div>;
          })}
        </section>
        <div className="grid min-w-0 gap-4 [&>*]:!my-0">
          {selected && <button className="btn" onClick={returnToSelection}>Zurück zur Auswahl</button>}
        {engineVersionAtLeast(run.engine_version, "m4.15.0") && <p>Kosten werden im Jahr der Zahlung berücksichtigt (Wertstellung des Bankumsatzes oder vom Verwalter erklärtes Zahlungsdatum, je Position angegeben); Heizung und Warmwasser (zentral) folgen ihrem Verbrauchszeitraum.</p>}
        {ownerIds.filter(oid => !selected || selected.ownerId === oid).map((oid) => (
          <div className="card grid gap-4 weg-owner-statement [&>*]:!my-0" key={oid}>
            <h3 ref={selected ? reviewHeading : undefined} tabIndex={selected ? -1 : undefined}><BreakableText>{ownerName(oid === "—" ? null : oid)}</BreakableText></h3>
            {run.owner_results?.filter(o => o.owner_profile_id === oid).map(o => (
              <div className="grid gap-4 [&>*]:!my-0" key={o.owner_profile_id}>
              {ownerScope && <p>{o.units == null ? "Der Kostenanteil, die Abrechnungsspitze" : "Die erhaltene Abrechnungsspitze"}, die Hausgeld- und Sonderumlage-Beträge sowie der Zahlbetrag gelten für <BreakableText>{context.owner}</BreakableText> und alle Einheiten des Eigentümers im Abrechnungsobjekt.</p>}
              {o.units?.filter(u => selected?.unit === u.unit_number).map(u => <UnitSpitzeBlock key={u.unit_number} unit={u} resolvedOn={run.resolution_date} />)}
              <section className="weg-owner-balance" aria-label={`Hausgeld-Abgleich · ${ownerName(oid)}`}>
                {o.units == null && <p>Kostenanteil (Ist)<BreakableText>{ownerScope}</BreakableText>: {eur(o.owner_cost_total)}</p>}
                <dl>
                  {balanceRows(o, run.resolution_date, !!selected).map(([label, value]) => <div key={label}>
                    <dt>{label}<BreakableText>{ownerScope}</BreakableText></dt><dd>{value}</dd>
                  </div>)}
                </dl>
                <p><strong>{Number(o.payment_amount) < 0 ? "Guthaben zugunsten des Eigentümers" : Number(o.payment_amount) > 0 ? "Zahlung an die Gemeinschaft" : "Ausgeglichen"}</strong></p>
                {o.units == null
                  ? <p>{run.resolution_date ? `Nur die Abrechnungsspitze ist am ${formatDate(run.resolution_date)} beschlossen` : "Die Abrechnungsspitze ist vorläufig, solange kein Beschluss verknüpft ist"}; Rückstände werden aus dem Wirtschaftsplan geschuldet. Der Zahlbetrag verrechnet die Spitze mit Rückstand oder Guthaben aus Hausgeld und begründet keinen neuen Anspruch.</p>
                  : <>
                    <p>Die Abrechnungsspitze ist je Einheit ein Betrag: Kosten der Einheit zuzüglich Rücklagen-Soll, abzüglich Hausgeld-Soll und Sonderumlage-Soll der Einheit. Sie wird den Eigentümern der Einheit {onTheDay ? "am Tag des Beschlusses" : `am Stichtag ${formatDate(run.period_end)}`} zugerechnet, Miteigentümern nach ihren Anteilen, und ist {run.resolution_date ? `am ${formatDate(run.resolution_date)} beschlossen (§ 28 Abs. 2 WEG).` : "vorläufig, solange kein Beschluss verknüpft ist."} Frühere Eigentümer der Einheit erhalten sie nicht. Rückstände werden aus dem Wirtschaftsplan geschuldet. Der Zahlbetrag verrechnet die erhaltene Spitze mit Rückstand oder Guthaben aus Hausgeld und begründet keinen neuen Anspruch.</p>
                    {o.ownership_periods
                      .filter(p => onTheDay ? !o.units!.some(u => u.unit_number === p.unit_number) : p.valid_to < run.period_end)
                      .map((p, i) => <p key={i}>Einheit <BreakableText>{p.unit_number}</BreakableText>: Am {formatDate(onTheDay ? run.resolution_date! : run.period_end)} ist ein anderer Eigentümer der Einheit; er erhält deren Abrechnungsspitze.</p>)}
                  </>}
                {o.plan_soll == null
                  ? <p>Für Sie weist diese Abrechnung keine eigenen Hausgeld-Beträge des Abrechnungszeitraums aus, nur die Abrechnungsspitze.</p>
                  : <p>Quelle: Soll aus dem verknüpften Wirtschaftsplan; {engineVersionAtLeast(run.engine_version, "m4.19.0")
                    ? <>gezahlt aus gebuchten Hausgeldzahlungen dieses Eigentümers und Objekts mit Wertstellung im Abrechnungszeitraum, einschließlich Erstattungen. Eine Zahlung, die erst nach dem Abschluss ihres Jahres gebucht wurde, zählt einmal in der ersten noch nicht finalisierten Abrechnung; der Storno einer bereits abgerechneten Zahlung zählt in der Abrechnung des Jahres, in dem er gebucht wurde. </>
                    : <>gezahlt aus gebuchten, nicht stornierten Hausgeldzahlungen dieses Eigentümers und Objekts im Abrechnungszeitraum ({byValueDate ? "nach Wertstellung" : "Periodenzuordnung"}, einschließlich Erstattungen). </>}{run.engine_version === "m4.4.0" && <>Gesondert gebuchte Rücklagenzahlungen zählen nur, soweit das Hausgeld-Soll nicht bereits durch Hausgeldzahlungen gedeckt ist; ein Überschuss bleibt in der Rücklage. </>}{run.payment_transition && <>Die Abrechnung für den vorherigen Zeitraum {formatDate(run.payment_transition.previous_period_start)} bis {formatDate(run.payment_transition.previous_period_end)} zählte Zahlungen nach dem zugeordneten Monat: Was sie bereits berücksichtigt hat, zählt hier nicht erneut; in ihrem Zeitraum eingegangene Zahlungen für spätere Monate werden hier einmalig nachgeholt, soweit sie nicht schon berücksichtigt wurden. </>}Offene oder ungebuchte Zahlungen zählen nicht. Bei Eigentümerwechsel bleiben Zahlungen beim zugeordneten Eigentümer.</p>}
                {o.takebacks?.length ? <TakeBacks takebacks={o.takebacks} /> : null}
                {o.refund_takebacks?.length ? <RefundTakeBacks refunds={o.refund_takebacks} /> : null}
                {o.late_bookings?.length ? <LateBookings lateBookings={o.late_bookings} /> : null}
                {o.levy_soll != null && <p>Sonderumlage: Soll aus den beschlossenen Sonderumlagen, die im Abrechnungszeitraum fällig waren, verteilt auf die Eigentümer am Fälligkeitstag. Sie vermindert die Abrechnungsspitze als zusätzliches Soll; ein Überschuss oder Fehlbetrag erscheint als Guthaben oder Nachschuss. Gezahlt aus gebuchten, nicht stornierten Sonderzahlungen dieses Eigentümers und Objekts {byValueDate && "mit Wertstellung "}im Abrechnungszeitraum. Der Zahlbetrag verrechnet zusätzlich den Rückstand oder das Guthaben aus der Sonderumlage.</p>}
                {o.plan_soll != null && <>
                  <p>Eigentümerzuordnung im Abrechnungszeitraum:</p>
                  {o.ownership_periods.map((p, i) => <p key={i}>Einheit <BreakableText>{p.unit_number}</BreakableText>: {formatDate(p.valid_from)} bis {formatDate(p.valid_to)}</p>)}
                </>}
              </section>
              </div>
            ))}
            {!ownerBearsNoCost(oid) && <div className="grid gap-4 [&>*]:!my-0">
            {selected && <div className="actions">
              <button type="button" className="btn" aria-expanded={evidence} ref={evidenceButton} onClick={openEvidence}>Kostenaufstellung ansehen</button>
            </div>}
            {(!selected || evidence) && <>
              {selected && <>
                <h4 tabIndex={-1} ref={evidenceHeading}>Kostenaufstellung<BreakableText>{ownerScope}</BreakableText></h4>
                <p><BreakableText>{ownerScope ? `Gespeicherte Kostenpositionen für ${context.owner}, alle Einheiten.` : oid === "—" ? "Gespeicherte Positionen der Rücklage." : "Gespeicherte Positionen"}</BreakableText></p>
                <div className="actions">
                  <button className="btn" onClick={closeEvidence}>Zurück zur Einzelabrechnung</button>
                </div>
              </>}
              <DataTable wide>
                {/* The statements of the owners of one run are tables of the same four columns: the key and the two amounts take the same share of every card from 1024 px, so "Gesamt" and "Betrag" line up from one owner to the next. */}
                <colgroup><col /><col className="lg:w-[22%]" /><col className="lg:w-[16%]" /><col className="lg:w-[16%]" /></colgroup>
                <thead><tr><th>Position</th><th>Schlüssel</th><th className="numeric">Gesamt</th><th className="numeric">Betrag</th></tr></thead>
                <tbody>
                  {ownerLines(oid).filter(l => !run.owner_results?.some(o => o.owner_profile_id === oid) || !["PLAN_ADVANCE", "ABRECHNUNGSSPITZE", "ADVANCE_PAYMENT"].includes(l.line_type)).map((l) => {
                    const isSummary = l.line_type !== "COST" && l.line_type !== "RESERVE_CONTRIBUTION";
                    const isSpitze = l.line_type === "ABRECHNUNGSSPITZE";
                    return (
                      <tr key={l.id} className={isSummary ? (isSpitze ? "font-bold" : "font-semibold") : undefined}>
                        <td data-label="Position">
                          <span><BreakableText>{LINE_LABELS[l.line_type] ?? l.label}</BreakableText></span>
                          {l.note ? <div className="text-sm text-muted-foreground italic"><BreakableText>{l.note.replace(
                            /^nicht umlagef(?:ae|ä)hig \(Eigent(?:ue|ü)merkosten\)(?= · |$)/,
                            "nicht umlagefähig (Eigentümerkosten)",
                          )}</BreakableText></div> : null}
                        </td>
                        <td data-label="Schlüssel">{distributionLabel(l.distribution_key)}</td>
                        <td data-label="Gesamt" className="numeric">{l.total_amount != null ? formatMoney(centsFromDecimal(l.total_amount)) : "—"}</td>
                        <td data-label="Betrag" className="numeric">
                          <span className={isSpitze ? spitzeTone(l.amount) : undefined}>{isSpitze ? directedAmount(l.amount) : formatMoney(centsFromDecimal(l.amount))}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </DataTable></>}
            </div>}
          </div>
        ))}
        </div>
      </div>)}
      {(!isDraft || canWrite) && <WegDraftDelete key={`delete-${run.id}`} run={run} disabled={busy || planBusy} />}

      {isFinalized && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Finalisiert und unveränderbar.
          {run.snapshot_sha256 && <div className="text-sm">Snapshot SHA-256: <code className="break-all">{run.snapshot_sha256}</code></div>}
        </Notice>
      )}

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Übersicht</h2>
        <dl className="weg-overview">
          <dt className={keyTerm}>Objekt</dt><dd className={keyValue}><Link to={`/objekte/${run.property_id}`} className="link"><BreakableText>{context.property}</BreakableText></Link></dd>
          <dt className={keyTerm}>Zeitraum</dt><dd className={keyValue}>{context.period}</dd>
          {run.total_cost != null && <><dt className={keyTerm}>Gesamtkosten (Ist, ohne Rücklage)</dt><dd className={`${keyValue} whitespace-nowrap tabular-nums`}>{eur(run.total_cost)}</dd></>}
          {run.balance != null && <><dt className={keyTerm}>Σ Abrechnungsspitze</dt><dd className={`${keyValue} whitespace-nowrap tabular-nums`}>{eur(run.balance)}</dd></>}
          <dt className={keyTerm}>Engine-Version</dt><dd className={keyValue}><code>{run.engine_version}</code></dd>
          {run.finalized_at && <><dt className={keyTerm}>Finalisiert am</dt><dd className={keyValue}>{formatDateTime(run.finalized_at)}</dd></>}
        </dl>
      </div>

      <ReserveLedgerPanel key={run.id} runId={run.id} propertyId={run.property_id} status={run.status} formatError={wegReviewError} readOnly={!canWrite} disabled={busy || planBusy} refreshKey={ledgerRefresh} onOpeningLoaded={setCurrentOpening}
        onChanged={() => { setLedgerVersion(v => v + 1); void run_(() => getWegRun(run.id), true); }} />
      {isDraft && canWrite && (
        <fieldset disabled={busy || planBusy} className="card grid gap-4 [&>*]:!my-0">
          <h2>Berechnung & begründete Rücklagenwerte</h2>
          <p>Zuführungen und Entnahmen werden aus Buchungen abgeleitet; Korrekturen erfolgen mit Bezug im Rücklagenbuch. Den Anfangsbestand können Sie im ersten Rücklagenjahr mit Begründung importieren.</p>
          <p>{run.engine_version === "m4.4.0"
            ? "Für den Zahlbetrag zählen ausschließlich gebuchte, nicht stornierte Hausgeldzahlungen und gesondert gebuchte Rücklagenzahlungen, soweit das Hausgeld-Soll nicht bereits durch Hausgeldzahlungen gedeckt ist. Manuelle Angaben ersetzen keine Buchung."
            : "Für den Zahlbetrag zählen ausschließlich gebuchte, nicht stornierte Hausgeldzahlungen. Manuelle Angaben ersetzen keine Buchung."}</p>
          {paidOwners.length > 0 && <div className="form-grid select-caption-grid">
            {paidOwners.map((id) => <label className="weg-paid-owner select-caption-stack" key={id}><span><BreakableText>{paidLabel(id)}</BreakableText></span>
              <input inputMode="decimal" placeholder="Unbekannt" value={paidValues[id] ?? ""} onChange={(e) => setPaidValues({ ...paidValues, [id]: e.target.value })} />
            </label>)}
          </div>}
          <div className="actions">
            <button className="btn" onClick={handleTakePaidAdvances} disabled={busy}>
              Aus Zahlenstand übernehmen
            </button>
          </div>
          <p>Aktueller Anfangsbestand: {currentOpening === null ? 'Wird geladen …' : `${formatMoney(centsFromDecimal(currentOpening))}.`} Geben Sie bei einer Berichtigung den korrigierten Gesamtbestand und eine Begründung ein.</p>
          <div className="form-grid">
            <label>Rücklagen-Anfangsbestand
              <input type="text" inputMode="decimal" placeholder="700,00" value={opening} onChange={(e) => setOpening(e.target.value)} />
            </label>
            <label className="form-full-width">Begründung der Rücklagenwerte
              <textarea rows={3} value={reserveReason} maxLength={2000} onChange={e => setReserveReason(e.target.value)} />
            </label>
          </div>
      {costBlockers.length > 0 && <WegCostPayments costs={costBlockers} accounts={accounts} choices={costChoices}
        onChange={(costId, choice) => setCostChoices(previous => ({ ...previous, [costId]: choice }))} />}
      {run.status === "draft" && <FinancialCoverageReview key={ledgerVersion} formatError={wegReviewError} kind="settlement" subjectId={run.id} values={editor.request} blocked={editor.refusal?.message} onSaved={() => { void run_(() => getWegRun(run.id), true); }} />}
          <p>Berechnen speichert die Berechnung im Entwurf. Finalisieren speichert sie unveränderbar (GoBD). Gebuchte Zahlungen bleiben unverändert.</p>
          <div className="actions">
            <button className="btn" disabled={busy} onClick={() => send(computeWegRun)}>
              {busy ? "Berechnen..." : "Berechnen"}
            </button>
            <button className="btn btn--primary" disabled={busy} onClick={handleFinalize}>
              Finalisieren
            </button>
          </div>
        </fieldset>
      )}

      {isDraft && canWrite && <PlanSuccessorSelector key={`plan-${run.id}`} runId={run.id} disabled={busy} onBlockedChange={setPlanBusy} onApplied={() => setGeneration(value => value + 1)} />}
      {canWrite ? <FinancialCorrectionControls key={`correction-${run.id}`} run={run} /> : run.superseded_by_id && <Link className="link" to={`/weg-abrechnungen/${run.superseded_by_id}`}>Korrekturvorgang öffnen</Link>}

      {isFinalized && <StatementResolution key={`resolution-${run.id}`} run={run} canWrite={canWrite} disabled={busy}
        onLink={resolutionId => { void run_(() => linkWegRunResolution(run.id, resolutionId)); }} />}

      {isDraft && !run.economic_plan_id && <Notice tone="error">Für diese Abrechnung fehlt der Wirtschaftsplan. Bitte zuerst einen finalisierten Wirtschaftsplan anlegen. {canWrite && <Link className="link underline" to="/wirtschaftsplaene">Zu den Wirtschaftsplänen</Link>}</Notice>}

    </div>
  );
}
