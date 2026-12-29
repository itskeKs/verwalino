import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { useConfirm } from "../components/ui/useConfirm";
import { originLabel, runLabel, categoryLabel, distributionLabel } from "../lib/domainLabels";
import { DateField } from "../components/ui/date-field";
import { ListBackLink } from "../components/ListBackLink";
import "./SettlementJourney.css";
import { SettlementCorrectionGroup, CorrectionGroupSuccess } from "../components/SettlementCorrectionGroup";
import { SettlementContext } from "../components/SettlementContext";
import { settlementContext, settlementDirected, settlementResult, settlementUnitLabel } from "../lib/settlementContext";
import { SettlementCostEvidence } from "../components/SettlementCostEvidence";
import { HeatingInputs } from "../components/HeatingInputs";
import { CommercialPreallocationInputs } from "../components/CommercialPreallocationInputs";
import { commercialRulesPayload } from "../lib/commercialPreallocation";
import { heatingConfigsForInput, heatingPayload, useHeatingCandidates } from "../lib/heatingInputs";
import { FinancialCoverageReview } from "../components/FinancialCoverageReview";
import { ANY_DECIMALS, amountInputValue, amountReader, parseGermanAmount, parseGermanQuantity, quantityInputValue, quantityMessage, type AmountReader } from "../lib/germanAmount";
/**
 * Settlement detail page -- view, compute, preview, finalize, PDF download, correction.
 *
 * M3 Betriebskostenabrechnung:
 * - Draft: edit advance payments, enter structured inputs (external amounts,
 *   unit metrics), compute, preview. Engine 422 errors are shown clearly
 *   so the user can supply missing values.
 * - Finalized: read-only with GoBD notice, snapshot SHA-256, PDF download.
 *   Corrections use Storno/Neu; accepting an advance proposal appends rent history
 *   without changing the lease or finalized settlement.
 * - Lines display all BGH-Pflichtangaben: total cost per category,
 *   distribution key, base share, time share, tenant amount, then
 *   sum / advance payment / balance.
 *
 * Money values are displayed as-is from the backend (string decimals, no float).
 */

import { useEffect, useLayoutEffect, useState, useCallback, useRef } from "react";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney, formatDecimal } from "../lib/format";
import { useParams, Link, useNavigate } from "react-router-dom";
import {
  getSettlement,
  getConsumptionSuggestions,
  getAdvanceProposal,
  applyAdvanceProposal,
  setAdvancePayments,
  setAdvancePaymentsDerived,
  computeSettlement,
  previewSettlement,
  finalizeSettlement,
  createSettlementCorrection,
  deleteSettlement,
  settlementPdfUrl,
  listProperties,
  listLeases,
  listUnits,
  listTenantProfiles,
  listPersons,
  listCostEntries,
  listCostCategories,
} from "../api/endpoints";
import type {
  AdvanceProposal,
  ConsumptionSuggestion,
  LeaseRentChange,
  SettlementRun,
  SettlementLine,
  ComputeRequest,
  CommercialPreallocationIn,
  HeatingConfig,
  ExternalAmountIn,
  ManualAmountIn,
  UnitMetricIn,
  Property,
  LeaseRecord,
  Unit,
  TenantProfile,
  Person,
  CostEntry,
  CostCategory,
} from "../api/types";
import { useAuth } from "../auth/useAuth";
import { ApiError, errorMessage } from "../api/client";
import { MailDispatch } from "../components/MailDispatch";
import { fromDbDistributionKey } from "../lib/costVocabulary";
import { formatMeaFraction } from "../lib/mea";
import {
  needsExternalInput,
  needsManualInput,
  needsConsumption,
  needsPersonCount,
} from "../lib/settlementInputNeeds";

const FINALIZATION_NOTICE = "Beim Finalisieren wird die Abrechnung mit den gespeicherten Vorauszahlungen neu berechnet und unveränderbar gespeichert (GoBD). Änderungen sind nur als Korrekturabrechnung möglich.";

const STATUS_LABELS: Record<string, string> = {
  draft: "Entwurf",
  finalized: "Finalisiert",
};

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  finalized: "badge--confirmed",
};

function formatProposalMoney(value: string): string {
  // Group the decimal text directly: converting to Number can lose cents.
  return /^-?\d+(?:\.\d{1,2})?$/.test(value) ? formatMoney(centsFromDecimal(value)) : "Nicht verfügbar";
}

function isProposalDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

function nextProposalDate(periodEnd: string): string {
  if (!isProposalDate(periodEnd)) return "";
  const next = new Date(new Date(`${periodEnd}T00:00:00Z`).getTime() + 86_400_000).toISOString().slice(0, 10);
  return isProposalDate(next) ? next : "";
}

function AdvanceProposalSection({ runId, periodEnd }: { runId: string; periodEnd: string }) {
  const { session } = useAuth();
  const canApply = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [proposal, setProposal] = useState<AdvanceProposal | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [validFrom, setValidFrom] = useState(() => nextProposalDate(periodEnd));
  const [saving, setSaving] = useState(false);
  const [applyError, setApplyError] = useState<string | null>(null);
  const [receiptClosed, setReceiptClosed] = useState(false);
  const [result, setResult] = useState<LeaseRentChange | null>(null);
  const busy = useRef(false);
  const mounted = useRef(false);
  const combinedProposal = proposal?.advance_mode === "COMBINED";
  const singleAdvanceBlock = combinedProposal || (proposal != null && !proposal.advance_mode &&
    [proposal.heating_monthly_amount, proposal.current_heating_monthly_amount].every(value => /^0+(?:\.0+)?$/.test(value)));

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    let active = true;
    if (!isProposalDate(validFrom)) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setLoadError(null);
    getAdvanceProposal(runId, validFrom)
      .then((value) => {
        if (!active) return;
        if (value.accept_from !== validFrom) throw new Error("Der Vorschlag gehört nicht zum gewählten Datum. Bitte erneut laden.");
        setProposal(value);
      })
      .catch((err: unknown) => {
        if (active) setLoadError(errorMessage(err));
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [runId, validFrom, retry]);

  async function handleApply(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canApply || !proposal || busy.current || result) return;
    setApplyError(null);
    if (!isProposalDate(validFrom)) {
      // A malformed draft already has inline feedback. Keep the existing empty-date message.
      if (event.currentTarget.querySelector<HTMLInputElement>("input:invalid")?.validity.customError) return;
      setApplyError("Bitte ein gültiges Datum angeben.");
      return;
    }
    if (loading || loadError || proposal.accept_from !== validFrom) return;
    busy.current = true;
    setSaving(true);
    try {
      const change = await applyAdvanceProposal(runId, { valid_from: validFrom });
      if (mounted.current) setResult(change);
    } catch (err) {
      if (mounted.current) setApplyError(errorMessage(err));
    } finally {
      busy.current = false;
      if (mounted.current) setSaving(false);
    }
  }

  return (
    <section className="card" aria-labelledby="advance-proposal-heading">
      <h2 id="advance-proposal-heading">Vorauszahlungsvorschlag</h2>
      <ListState loading={loading} error={loadError} retry={() => setRetry((value) => value + 1)} empty={null} />
      {proposal && <>
        <p>Betriebskosten-Vorauszahlung{combinedProposal ? " inkl. Heizkosten" : ""}: <strong>{formatProposalMoney(proposal.monthly_amount)}</strong> monatlich (bisher {formatProposalMoney(proposal.current_monthly_amount)})</p>
        {!singleAdvanceBlock && <p>Heizkosten-Vorauszahlung: <strong>{formatProposalMoney(proposal.heating_monthly_amount)}</strong> monatlich (bisher {formatProposalMoney(proposal.current_heating_monthly_amount)})</p>}
        <p>Grundlage Betriebskosten{combinedProposal ? " inkl. Heizkosten" : ""}: {formatProposalMoney(proposal.tenant_cost)} Mieteranteil / {formatDecimal(proposal.months)} Monate
          {" "}({formatDate(proposal.period_start)} bis {formatDate(proposal.period_end)}).</p>
        {!singleAdvanceBlock && <p>Grundlage Heizkosten: {formatProposalMoney(proposal.heating_tenant_cost)} Mieteranteil / {formatDecimal(proposal.months)} Monate.</p>}
        <p>{combinedProposal ? "Die gemeinsame Vorauszahlung wird geändert." : singleAdvanceBlock ? "Nur die Betriebskosten-Vorauszahlung wird geändert." : "Beide Vorauszahlungen werden geändert."} Die Kaltmiete bleibt die am gewählten Tag gültige Rate.
          Der ursprüngliche Mietvertrag und die finalisierte Abrechnung bleiben unverändert.</p>
        {applyError && <Notice tone="error">{applyError}</Notice>}
        {result && !receiptClosed && <Notice tone="success" confirmation onClose={() => setReceiptClosed(true)}>Miethistorie ergänzt: ab {formatDate(result.valid_from)}, Kaltmiete {formatProposalMoney(result.base_rent)},
          {" "}Betriebskosten-Vorauszahlung{result.advance_mode === "COMBINED" ? " inkl. Heizkosten" : ""} {formatProposalMoney(result.advance_payment)}
          {result.advance_mode !== "COMBINED" && `, Heizkosten-Vorauszahlung ${formatProposalMoney(result.heating_advance_payment)}`} monatlich.</Notice>}
      </>}
      {canApply && !result && (proposal || !isProposalDate(validFrom)) && <form onSubmit={handleApply} noValidate>
        <label>Übernehmen ab
          <DateField value={validFrom} onChange={(event) => setValidFrom(event.target.value)} disabled={saving} required />
        </label>
        <div className="actions"><button className="btn btn--primary" type="submit" disabled={!proposal || saving || loading || !!loadError || (isProposalDate(validFrom) && proposal.accept_from !== validFrom)}>
          Vorauszahlungen übernehmen
        </button></div>
      </form>}
    </section>
  );
}

export function SettlementDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const { session } = useAuth();
  // The detail and its temporary evidence panel belong to this authenticated draft only.
  return <SettlementDetail key={JSON.stringify([runId, session?.user_id, session?.organization_id, session?.role])} runId={runId} />;
}

function commercialInputs(run: SettlementRun) {
  return (run.extra_inputs?.commercial_preallocations ?? []).map(rule => ({
    ...rule,
    commercial_amount: rule.commercial_amount == null ? null : amountInputValue(rule.commercial_amount),
    commercial_share_percent: rule.commercial_share_percent == null ? null : amountInputValue(rule.commercial_share_percent),
  }));
}

function SettlementDetail({ runId }: { runId?: string }) {
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";

  const [replacement, setReplacement] = useState<SettlementRun>();
  const [corrected, setCorrected] = useState<SettlementRun[]>([]);
  const [run, setRun] = useState<SettlementRun | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [costEntries, setCostEntries] = useState<CostEntry[]>([]);
  const [categories, setCategories] = useState<CostCategory[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionErrorCode, setActionErrorCode] = useState<string>();
  function recordActionError(err: unknown) {
    setActionError(errorMessage(err));
    setActionErrorCode(err instanceof ApiError ? err.code : undefined);
  }
  function clearActionError() {
    setActionError(null);
    setActionErrorCode(undefined);
  }
  const [actionLoading, setActionLoading] = useState(false);
  // Deleting a draft: the server's refusal takes the button away; one request at a time.
  const [deleting, setDeleting] = useState(false);
  const [deleteRefused, setDeleteRefused] = useState(false);
  const deleteLock = useRef(false);

  // Advance payments edit
  const [editingAdvance, setEditingAdvance] = useState(false);
  const [advanceValue, setAdvanceValue] = useState("");
  const [advanceErrors, setAdvanceErrors] = useState({ operating: false, heating: false });
  const [heatingAdvanceValue, setHeatingAdvanceValue] = useState("");

  // Structured inputs for compute
  const [externalAmounts, setExternalAmounts] = useState<ExternalAmountIn[]>([]);
  const [manualAmounts, setManualAmounts] = useState<ManualAmountIn[]>([]);
  const [unitMetrics, setUnitMetrics] = useState<UnitMetricIn[]>([]);
  const [heatingConfigs, setHeatingConfigs] = useState<HeatingConfig[]>([]);
  const [commercialRules, setCommercialRules] = useState<CommercialPreallocationIn[]>([]);
  const [commercialCommands, setCommercialCommands] = useState<CommercialPreallocationIn[]>([]);
  const [commercialAttempted, setCommercialAttempted] = useState(false);
  const [showInputs, setShowInputs] = useState(false);
  const [consumptionSuggestions, setConsumptionSuggestions] = useState<ConsumptionSuggestion[]>([]);
  const [manualConsumptionIds, setManualConsumptionIds] = useState<Set<string>>(new Set());
  const [consumptionLoading, setConsumptionLoading] = useState(false);
  const [consumptionError, setConsumptionError] = useState<string | null>(null);
  const [consumptionErrorCode, setConsumptionErrorCode] = useState<string>();
  const loadGeneration = useRef(0);

  // Preview lines (not persisted)
  const [previewRun, setPreviewRun] = useState<SettlementRun | null>(null);
  const [showPreview, setShowPreview] = useState(false);
  const [evidence, setEvidence] = useState<{ line: SettlementLine; source: "saved" | "preview"; row: number; origin: HTMLButtonElement } | null>(null);
  function closeEvidence() {
    evidence?.origin.focus();
    setEvidence(null);
  }
  const savedCostsHeading = useRef<HTMLHeadingElement>(null);
  const savedResultHeading = useRef<HTMLHeadingElement>(null);
  const previewCostsHeading = useRef<HTMLHeadingElement>(null);
  const focusAfterCalculation = useRef<"saved" | "preview" | null>(null);
  function closeEvidenceForCalculation(source: "saved" | "preview") {
    if (evidence) focusAfterCalculation.current = source;
    setEvidence(null);
  }
  useLayoutEffect(() => {
    if (focusAfterCalculation.current === "preview") previewCostsHeading.current?.focus();
    if (focusAfterCalculation.current === "saved" || document.activeElement === savedResultHeading.current) {
      (savedCostsHeading.current ?? savedResultHeading.current)?.focus();
    }
    focusAfterCalculation.current = null;
  });

  const advanceLines = run?.lines.filter(line => line.line_type === "ADVANCE_PAYMENT") ?? [];
  const hasCombinedAdvance = advanceLines.some(line => line.label === "Betriebskosten-Vorauszahlungen inkl. Heizkosten");
  const hasUnallocatedAdvance = advanceLines.some(line => line.label === "Vorauszahlungen ohne Aufteilung");
  const singleAdvanceBlock = advanceLines.length === 1;
  const advanceSummaryLabel = singleAdvanceBlock ? advanceLines[0].label :
    advanceLines.length === 0 || hasUnallocatedAdvance ? "Vorauszahlungen" :
    hasCombinedAdvance ? "Betriebs- und gemeinsame Vorauszahlungen" : "Betriebskosten-Vorauszahlungen";
  const isDraft = run?.status === "draft";
  const isFinalized = run?.status === "finalized";
  const canDelete = isDraft && run?.run_type === "BK_MIETER" && !run?.delete_restriction && !deleteRefused
    && canWrite;

  const heatingCandidates = useHeatingCandidates(runId ?? "", heatingConfigs, canWrite && isDraft && run?.id === runId);
  const heatingBlocked = heatingConfigs.length > 0 && heatingCandidates.blocked;
  const genericEntries = costEntries.filter(entry => !heatingConfigs.some(config => config.cost_entry_id === entry.id));
  const commercialOptions = genericEntries.filter(entry => entry.superseded_by_id === null && entry.tenant_apportionable !== 'NICHT_UMLAGEFAEHIG'
    && entry.service_period_from <= (run?.period_end ?? '') && entry.service_period_to >= (run?.period_start ?? '')
    && ['MEA', 'AREA', 'HEATED_AREA', 'UNIT_COUNT', 'PERSON_COUNT', 'CONSUMPTION'].includes(fromDbDistributionKey(entry.tenant_distribution_key ?? '')))
    .map(entry => ({ id: entry.id, label: categories.find(category => category.id === entry.cost_category_id)?.label ?? 'Kostenposition' }));
  const consumptionBlocked = needsConsumption(genericEntries) && (consumptionLoading || Boolean(consumptionError));
  const heatingOptions = costEntries.flatMap(entry => {
    const category = categories.find(category => category.id === entry.cost_category_id);
    if (category?.code !== "HEIZUNG_ZENTRAL" && category?.code !== "WARMWASSER_ZENTRAL") return [];
    return [{ id: entry.id, label: category.label, kind: category.code === "HEIZUNG_ZENTRAL" ? "HEATING" as const : "HOT_WATER" as const }];
  });

  function updateCommercialRule(rule: CommercialPreallocationIn) {
    const update = (current: CommercialPreallocationIn[]) => [
      ...current.filter(item => item.cost_entry_id !== rule.cost_entry_id), rule,
    ];
    setCommercialRules(update);
    setCommercialCommands(update);
  }

  function initStructuredInputs(entries: CostEntry[], r: SettlementRun) {
    setHeatingConfigs(heatingConfigsForInput(r.extra_inputs?.heating_inputs ?? []));
    setCommercialRules(commercialInputs(r));
    setCommercialCommands([]);
    setCommercialAttempted(false);
    setManualConsumptionIds(new Set());
    setConsumptionSuggestions([]);
    setConsumptionError(null);
    setConsumptionErrorCode(undefined);
    setConsumptionLoading(false);
    const unitId = r.unit_id;
    if (!unitId) return;

    // External amounts: one entry per cost_entry that uses EXTERNAL key
    const externals: ExternalAmountIn[] = entries
      .filter(needsExternalInput)
      .map((e) => ({
        cost_entry_id: e.id,
        unit_id: unitId,
        tenant_amount: "",
      }));
    setExternalAmounts(externals.map(row => {
      const saved = r.extra_inputs?.external_amounts?.find(item => item.cost_entry_id === row.cost_entry_id && item.unit_id === row.unit_id);
      return saved ? { ...saved, tenant_amount: amountInputValue(saved.tenant_amount) } : row;
    }));

    // Manual amounts: one entry per cost_entry that uses MANUAL key
    const manuals: ManualAmountIn[] = entries
      .filter(needsManualInput)
      .map((e) => ({
        cost_entry_id: e.id,
        unit_id: unitId,
        amount: "",
      }));
    setManualAmounts(manuals.map(row => {
      const saved = r.extra_inputs?.manual_amounts?.find(item => item.cost_entry_id === row.cost_entry_id && item.unit_id === row.unit_id);
      return saved ? { ...saved, amount: amountInputValue(saved.amount) } : row;
    }));

    // New persons calculations use the unit history; retain old frozen extras for display.
    const hasConsumption = needsConsumption(entries);
    const hasPersons = r.status !== "draft" && needsPersonCount(entries);
    if (hasConsumption || hasPersons) {
      setUnitMetrics(r.extra_inputs?.unit_metrics?.length ? r.extra_inputs.unit_metrics.map(row => ({ ...row,
        consumption: row.consumption == null ? row.consumption : quantityInputValue(row.consumption), person_count: hasPersons ? row.person_count : null })) : [
        {
          unit_id: unitId,
          consumption: hasConsumption ? "" : null,
          person_count: hasPersons ? undefined : null,
        },
      ]);
    } else {
      setUnitMetrics([]);
    }
  }

  const loadConsumption = useCallback(async (r: SettlementRun, entries: CostEntry[], generation: number) => {
    entries = entries.filter(entry => !r.extra_inputs?.heating_inputs?.some(config => config.cost_entry_id === entry.id));
    if (r.status !== "draft" || !needsConsumption(entries)) {
      const saved = r.extra_inputs?.unit_metrics ?? [];
      setManualConsumptionIds(new Set(saved.filter(row => row.consumption != null).map(row => row.unit_id)));
      return;
    }
    setConsumptionLoading(true);
    setConsumptionError(null);
    setConsumptionErrorCode(undefined);
    try {
      const sources = await getConsumptionSuggestions(r.id);
      if (generation !== loadGeneration.current) return;
      setConsumptionSuggestions(sources);
      const saved = r.extra_inputs?.unit_metrics ?? [];
      setManualConsumptionIds(new Set(saved.filter(row => row.consumption != null).map(row => row.unit_id)));
      setUnitMetrics(previous => sources.length ? sources.map(source => ({
        unit_id: source.unit_id, consumption: quantityInputValue(saved.find(row => row.unit_id === source.unit_id)?.consumption ?? source.consumption),
        person_count: null,
      })) : previous);
    } catch (err) {
      if (generation === loadGeneration.current) {
        setConsumptionError(errorMessage(err));
        setConsumptionErrorCode(err instanceof ApiError ? err.code : undefined);
      }
    } finally {
      if (generation === loadGeneration.current) setConsumptionLoading(false);
    }
  }, []);

  const reload = useCallback(() => {
    if (!runId) return;
    const generation = ++loadGeneration.current;
    let active = true;
    setLoading(true);
    setError(null);
    Promise.all([
      getSettlement(runId),
      listProperties(),
      listLeases(),
      listUnits(),
      listTenantProfiles(),
      listPersons(),
      listCostCategories(),
    ])
      .then(async ([r, p, l, u, tp, per, c]) => {
        if (!active || generation !== loadGeneration.current) return;
        setRun(r);
        if (r.superseded_by_id) {
          getSettlement(r.superseded_by_id).then(item => {
            if (active && generation === loadGeneration.current) setReplacement(item);
          }).catch(() => { /* Keep the neutral link when the status is unavailable. */ });
        }
        setProperties(p);
        setLeases(l);
        setUnits(u);
        setTenantProfiles(tp);
        setPersons(per);
        setCategories(c);
        setAdvanceValue(amountInputValue(r.advance_payments_total));
        setHeatingAdvanceValue(amountInputValue(r.heating_advance_payments_total));
        // Load cost entries for the property
        if (r.property_id) {
          const entries = await listCostEntries({ property_id: r.property_id, status: "confirmed" });
          if (!active || generation !== loadGeneration.current) return;
          setCostEntries(entries);
          initStructuredInputs(entries, r);
          await loadConsumption(r, entries, generation);
        }
      })
      .catch((err) => {
        if (!active || generation !== loadGeneration.current) return;
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (active && generation === loadGeneration.current) setLoading(false); });
    return () => { active = false; if (generation === loadGeneration.current) loadGeneration.current++; };
  }, [runId, loadConsumption]);

  useEffect(() => {
    return reload();
  }, [reload]);

  const records = { properties, leases, units, tenantProfiles, persons };
  function correctionLabel(item: SettlementRun) {
    const { tenant, unit, period } = settlementContext(item, records);
    return `${tenant}, ${unit}, ${period}`;
  }
  const context = run ? settlementContext(run, records) : null;

  function getUnitLabel(id: string): string {
    const unit = units.find((u) => u.id === id);
    if (unit) return settlementUnitLabel(unit);
    return consumptionSuggestions.find(source => source.unit_id === id)?.unit_label ?? "Einheit";
  }

  /** The label of a unit's consumption field, as its own label names it. */
  const consumptionLabel = (unitId: string) => `Verbrauch (${getUnitLabel(unitId)})`;
  // The consumption of a unit has no limit of decimals on the server (`Decimal(...)`); a text of only spaces is nothing entered, as for the actions.
  const consumptionEntered = (metric: UnitMetricIn) => !!metric.consumption?.trim();
  const consumptionInvalid = (metric: UnitMetricIn) => consumptionEntered(metric) && parseGermanQuantity(metric.consumption!, ANY_DECIMALS) === null;

  function getCategoryLabel(code: string | null): string {
    if (!code) return "—";
    const cat = categories.find((c) => c.code === code);
    return categoryLabel(cat);
  }

  function costLabel(id: string) {
    const entry = costEntries.find((e) => e.id === id);
    if (!entry) return "Kostenposition";
    const cat = categories.find((c) => c.id === entry.cost_category_id);
    const name = cat?.label ?? (entry.document_number || "Kostenposition");
    const version = entry.counted_entry_id && entry.counted_entry_id !== id ? " (bisher)"
      : costEntries.some(other => other.id !== id && other.counted_entry_id === id) ? " (korrigiert)" : "";
    return name + version;
  }

  /** The external and manual amounts that were entered, as decimals; `amounts.refusal` names the first one that is no amount. */
  function readExtraAmounts(amounts: AmountReader) {
    const entered = (id: string) => !heatingConfigs.some(config => config.cost_entry_id === id);
    return {
      external_amounts: externalAmounts.filter((e) => e.tenant_amount !== "" && entered(e.cost_entry_id))
        .map(e => ({ ...e, tenant_amount: amounts.required(costLabel(e.cost_entry_id), e.tenant_amount) })),
      manual_amounts: manualAmounts.filter((m) => m.amount !== "" && entered(m.cost_entry_id))
        .map(m => ({ ...m, amount: amounts.required(costLabel(m.cost_entry_id), m.amount) })),
    };
  }

  function buildComputeRequest(amounts: AmountReader): ComputeRequest {
    setCommercialAttempted(true);
    return {
      ...(commercialCommands.length ? { commercial_preallocations: commercialRulesPayload(commercialCommands) } : {}),
      heating_inputs: heatingPayload(heatingConfigs),
      ...readExtraAmounts(amounts),
      unit_metrics: readUnitMetrics(amounts),
    };
  }

  /** The consumptions that were entered, as decimals; `amounts.refusal` names the first one that is no quantity. */
  function readUnitMetrics(amounts: AmountReader) {
    return unitMetrics
      .filter((u) => needsConsumption(genericEntries) && manualConsumptionIds.has(u.unit_id) && consumptionEntered(u))
      .map((u) => ({ ...u, consumption: amounts.quantity(consumptionLabel(u.unit_id), u.consumption ?? "", ANY_DECIMALS), person_count: null }));
  }

  // --- Actions ---

  async function handleSaveAdvance() {
    const operatingChanged = advanceValue !== amountInputValue(run?.advance_payments_total);
    const heatingChanged = heatingAdvanceValue !== amountInputValue(run?.heating_advance_payments_total);
    if (!runId || (!operatingChanged && !heatingChanged)) {
      setEditingAdvance(false);
      return;
    }
    const operating = parseGermanAmount(advanceValue);
    const heating = parseGermanAmount(heatingAdvanceValue);
    const errors = { operating: operatingChanged && operating === null, heating: heatingChanged && heating === null };
    setAdvanceErrors(errors);
    if (errors.operating || errors.heating) return;
    setActionLoading(true);
    clearActionError();
    try {
      const updated = await setAdvancePayments(runId, {
        ...(operatingChanged && operating !== null ? { advance_payments_total: operating } : {}),
        ...(heatingChanged && heating !== null ? { heating_advance_payments_total: heating } : {}),
      });
      setRun(updated);
      setAdvanceValue(amountInputValue(updated.advance_payments_total));
      setHeatingAdvanceValue(amountInputValue(updated.heating_advance_payments_total));
      setEditingAdvance(false);
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDeriveAdvance() {
    if (!runId || !run) return;
    const year = run.period_start ? parseInt(run.period_start.slice(0, 4), 10) : null;
    if (!year) return;
    const confirmed = await confirm({
      title: "Aus Zahlungen ableiten",
      description: `Betriebskosten- und Heizkosten-Vorauszahlungen aus erfassten Zahlungen für ${year} ableiten?`,
      action: "Aus Zahlungen ableiten",
    });
    if (!confirmed) return;
    setActionLoading(true);
    clearActionError();
    try {
      const updated = await setAdvancePaymentsDerived(runId, year);
      setRun(updated);
      setAdvanceValue(amountInputValue(updated.advance_payments_total));
      setHeatingAdvanceValue(amountInputValue(updated.heating_advance_payments_total));
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  function handleConsumptionRetry() {
    if (run) void loadConsumption(run, costEntries, loadGeneration.current);
  }

  async function handleCompute() {
    if (!runId || !canWrite || consumptionBlocked || heatingBlocked) return;
    setActionLoading(true);
    clearActionError();
    setShowPreview(false);
    closeEvidenceForCalculation("saved");
    try {
      const amounts = amountReader();
      const request = buildComputeRequest(amounts);
      if (amounts.refusal) { setActionError(amounts.refusal.message); return; }
      const result = await computeSettlement(runId, request);
      setRun(result);
      setCommercialRules(commercialInputs(result));
      setCommercialCommands([]);
      setCommercialAttempted(false);
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  async function handlePreview() {
    if (!runId || !canWrite || consumptionBlocked || heatingBlocked) return;
    setActionLoading(true);
    clearActionError();
    try {
      const amounts = amountReader();
      const request = buildComputeRequest(amounts);
      if (amounts.refusal) { setActionError(amounts.refusal.message); return; }
      const result = await previewSettlement(runId, request);
      closeEvidenceForCalculation("preview");
      setPreviewRun(result);
      setShowPreview(true);
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  async function handleFinalize() {
    if (!runId || !canWrite || consumptionBlocked || heatingBlocked) return;
    const checked = amountReader();
    readExtraAmounts(checked);
    readUnitMetrics(checked);
    if (checked.refusal) { clearActionError(); setActionError(checked.refusal.message); return; }
    const confirmed = await confirm({
      title: `Abrechnung für ${context?.tenant}, ${context?.unit}, ${context?.period} finalisieren?`,
      description: FINALIZATION_NOTICE,
      action: "Finalisieren",
    });
    if (!confirmed) return;
    setActionLoading(true);
    clearActionError();
    try {
      const result = await finalizeSettlement(runId, buildComputeRequest(amountReader()));
      setRun(result);
      setCommercialRules(commercialInputs(result));
      setCommercialCommands([]);
      setCommercialAttempted(false);
      setShowPreview(false);
      closeEvidenceForCalculation("saved");
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDelete() {
    if (!runId || !run || deleteLock.current) return;
    const what = [
      context?.tenant,
      context?.unit,
      context?.period,
    ].filter(Boolean).join(", ");
    const confirmed = await confirm({
      title: `Entwurf der Betriebskostenabrechnung für ${what} endgültig löschen?`,
      description: "Der Entwurf wird mit seinen Eingaben entfernt, das lässt sich nicht rückgängig machen. " +
        "Für diesen Zeitraum kann danach eine neue Abrechnung angelegt werden.",
      action: "Entwurf löschen",
      destructive: true,
    });
    if (!confirmed) return;
    deleteLock.current = true;
    setDeleting(true);
    setActionLoading(true);
    clearActionError();
    try {
      await deleteSettlement(runId);
      navigate("/abrechnungen", { state: { notice: `Der Entwurf für ${what} wurde gelöscht.` } });
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        navigate("/abrechnungen", { state: { notice: `Der Entwurf für ${what} war bereits gelöscht.` } });
        return;
      }
      if (err instanceof ApiError && err.status === 409) setDeleteRefused(true);
      recordActionError(err);
    } finally {
      deleteLock.current = false;
      setDeleting(false);
      setActionLoading(false);
    }
  }

  async function handleCorrection() {
    if (!runId) return;
    const confirmed = await confirm({
      title: "Korrekturabrechnung erstellen?",
      description: "Die bestehende Abrechnung bleibt " +
        "unverändert erhalten (Storno/Neu). Ein neuer Entwurf wird angelegt.",
      action: "Korrekturabrechnung erstellen",
    });
    if (!confirmed) return;
    setActionLoading(true);
    clearActionError();
    try {
      const newRun = await createSettlementCorrection(runId);
      navigate(`/abrechnungen/${newRun.id}`);
    } catch (err) {
      recordActionError(err);
    } finally {
      setActionLoading(false);
    }
  }

  function handleDownloadPdf() {
    if (!runId) return;
    window.open(settlementPdfUrl(runId), "_blank");
  }

  function correctiveStep(code?: string) {
    if (code === "SCOPE_ACCOUNT_UNCLASSIFIED" && session?.role === "OWNER_ADMIN") return <div><Link to="/bankkonten" className="btn">Zu den Bankkonten</Link></div>;
    if (code === "SCOPE_INPUTS_UNCLASSIFIED" && session?.role === "OWNER_ADMIN") return <div><Link to="/berechtigungen/bestand" className="btn">Bestand prüfen</Link></div>;
    if (code === "financial_inputs_incomplete") return <div><button type="button" className="btn" onClick={() => document.querySelector<HTMLElement>('[aria-label="Datengrundlage bestätigen"] textarea')?.focus()}>Zur Datengrundlage</button></div>;
    return null;
  }

  // --- Render helpers ---

  function renderLines(lines: SettlementLine[], source: "saved" | "preview") {
    const costLines = lines.filter((l) => l.line_type === "COST");
    const summaryLines = lines.filter(
      (l) => l.line_type === "ADVANCE_PAYMENT" || l.line_type === "BALANCE" || l.line_type === "SUBTOTAL",
    );

    return (
      <div className="grid min-w-0 gap-4 [&>*]:!my-0">
        <h3 ref={source === "saved" ? savedCostsHeading : previewCostsHeading} tabIndex={-1}>Kostenaufstellung</h3>
        {costLines.length === 0 ? (
          <ListState loading={false} error={null} empty="Keine Kostenpositionen berechnet. Bitte zuerst berechnen." />
        ) : (
          <DataTable wide>
              <thead>
                <tr>
                  <th>Kostenart</th>
                  <th className="numeric">Gesamtkosten</th>
                  <th>Umlageschlüssel</th>
                  <th>Anteilsbasis</th>
                  <th>Zeitanteil</th>
                  <th className="numeric">Mieteranteil</th>
                </tr>
              </thead>
              <tbody>
                {costLines.map((ln, idx) => (
                  <tr key={ln.id || idx}>
                    <td data-label="Kostenart">
                      <div className="grid gap-2">
                        <strong><BreakableText>{ln.label}</BreakableText></strong>
                      {ln.cost_entry_id && <div><button type="button" className="btn" aria-expanded={evidence?.line === ln && evidence.source === source} onClick={event => setEvidence({ line: ln, origin: event.currentTarget, source, row: idx })}>Kostenposition und Beleg ansehen</button></div>}
                      {ln.cost_category_code && getCategoryLabel(ln.cost_category_code) !== ln.label && (
                        <div className="muted">
                          <BreakableText>{getCategoryLabel(ln.cost_category_code)}</BreakableText>
                        </div>
                      )}
                      {ln.note && (
                        <div className="muted italic">
                          <BreakableText>{ln.note}</BreakableText>
                        </div>
                      )}
                      </div>
                    </td>
                    <td data-label="Gesamtkosten" className="numeric">
                      {ln.total_amount != null ? formatMoney(centsFromDecimal(ln.total_amount)) : "—"}
                    </td>
                    <td data-label="Umlageschlüssel">
                      {ln.note?.startsWith("HeizkostenV intern:")
                        ? "HeizkostenV intern"
                        : distributionLabel(ln.distribution_key)}
                    </td>
                    <td data-label="Anteilsbasis">
                      {ln.distribution_base_share != null &&
                      ln.distribution_base_total != null
                        ? formatMeaFraction(ln.distribution_base_share, ln.distribution_base_total)
                        : "—"}
                    </td>
                    <td data-label="Zeitanteil">
                      {ln.time_share_days != null &&
                      ln.time_share_total_days != null
                        ? `${ln.time_share_days} / ${ln.time_share_total_days} Tage`
                        : "—"}
                    </td>
                    <td data-label="Mieteranteil" className="numeric">
                      {formatMoney(centsFromDecimal(ln.amount))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
        )}

        {context && evidence?.source === source && evidence.line.cost_entry_id && lines.includes(evidence.line) &&
          <SettlementCostEvidence key={`${evidence.source}-${evidence.row}-${evidence.line.id}-${evidence.line.cost_entry_id}`} entryId={evidence.line.cost_entry_id} line={evidence.line} context={context} onClose={closeEvidence} />}
        {/* Summary lines */}
        {summaryLines.length > 0 && (
          <DataTable aria-label="Zusammenfassung">
              <tbody>
                {summaryLines.map((ln, idx) => {
                  // The advance payments are plain amounts and keep their sign. The balance is the result and reads like the
                  // „Übersicht“: its row header is the direction and the amount has no sign. A subtotal „abzüglich
                  // Vorauszahlungen“ is a part of the result, so it names its direction too.
                  const result = ln.line_type === "BALANCE" ? settlementResult(ln.amount) : null;
                  return (
                    <tr
                      key={ln.id || `summary-${idx}`}>
                      <th scope="row" colSpan={ln.line_type === "SUBTOTAL" && !ln.note ? 2 : 1}><BreakableText>{result ? result.word : ln.label}</BreakableText></th>
                      {(ln.line_type !== "SUBTOTAL" || ln.note) && <td>
                        <span className="tabular-nums">{result ? result.amount : ln.line_type === "SUBTOTAL" ? settlementDirected(ln.amount) : formatMoney(centsFromDecimal(ln.amount))}</span>
                      </td>}
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
        )}
      </div>
    );
  }

  const visibleExternals = externalAmounts.filter(row => !heatingConfigs.some(config => config.cost_entry_id === row.cost_entry_id));
  const hasExternals = visibleExternals.length > 0;
  const hasManuals = manualAmounts.length > 0;
  const hasMetrics = unitMetrics.length > 0;
  const hasHouseholds = run?.status === "draft" && needsPersonCount(genericEntries);
  // The button that opens the card and the card itself read this.
  const hasStructuredInputs = hasExternals || hasManuals || hasMetrics || hasHouseholds;

  function renderStructuredInputs() {
    return (
      <div className="card">
        <h2>Strukturierte Eingaben</h2>
        {hasHouseholds && <>
          <h3>Personenzahl</h3>
          <p>Personenzahlen und Leerstand in der Haushaltshistorie jeder Einheit pflegen. Die Abrechnung verwendet die gespeicherten Personentage.</p>
          <ul className="grid gap-2">{units.filter(unit => unit.property_id === run?.property_id).map(unit => <li key={unit.id}>
            <Link className="link underline" to={`/objekte/${encodeURIComponent(unit.property_id)}/einheiten/${encodeURIComponent(unit.id)}`}><span><BreakableText>{`Haushalt für Einheit ${unit.number} bearbeiten`}</BreakableText></span></Link>
          </li>)}</ul>
        </>}
        {needsConsumption(genericEntries) && consumptionLoading && <p>Zählerbasis wird geladen …</p>}
        <p className="muted">
          Einige Kostenpositionen erfordern zusätzliche Angaben für die
          Berechnung. Fehlende Werte führen zu einer Fehlermeldung beim
          Berechnen.
        </p>

        {hasExternals && (
          <>
            <h3>
              Externe Heizkosten (je Einheit)
            </h3>
            <div className="form-grid [&>*]:!my-0">
              {visibleExternals.map((ext, idx) => (
                <label key={`ext-${idx}`}>
                  <span><BreakableText>{costLabel(ext.cost_entry_id)}</BreakableText></span>
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="700,00"
                    value={ext.tenant_amount}
                    onChange={(e) => {
                      setExternalAmounts(previous => previous.map(row => row === ext ? { ...row, tenant_amount: e.target.value } : row));
                    }}
                  />
                </label>
              ))}
            </div>
          </>
        )}

        {hasManuals && (
          <>
            <h3>
              Manuelle Beträge (je Einheit)
            </h3>
            <div className="form-grid [&>*]:!my-0">
              {manualAmounts.map((man, idx) => (
                <label key={`man-${idx}`}>
                  <span><BreakableText>{costLabel(man.cost_entry_id)}</BreakableText></span>
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="700,00"
                    value={man.amount}
                    onChange={(e) => {
                      const next = [...manualAmounts];
                      next[idx] = { ...man, amount: e.target.value };
                      setManualAmounts(next);
                    }}
                  />
                </label>
              ))}
            </div>
          </>
        )}

        {hasMetrics && (
          <>
            <h3>
              {run?.status === "draft" ? "Verbrauch" : "Verbrauch / Personenzahl"}
            </h3>
            {needsConsumption(genericEntries) && (
              <p id="settlement-consumption-period-hint" className="muted">
                Verbrauch der Einheit im gesamten Objekt-Abrechnungsjahr eingeben, auch bei gekürztem Mietzeitraum.
              </p>
            )}
            {run?.status !== "draft" && needsPersonCount(genericEntries) && (
              <p id="settlement-person-period-hint" className="muted">
                Personenzahlen je Einheit für das gesamte Objekt-Abrechnungsjahr in allen zugehörigen Abrechnungen gleich eingeben.
              </p>
            )}
            <div className="form-grid [&>*]:!my-0">
              {unitMetrics.map((m, idx) => (
                <div key={`metric-${idx}`} className="contents">
                  {needsConsumption(genericEntries) && (
                    <label>
                      <span><BreakableText>{`Verbrauch (${getUnitLabel(m.unit_id)})`}</BreakableText></span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="0,000"
                        aria-label={consumptionLabel(m.unit_id)}
                        aria-describedby={consumptionInvalid(m) ? `settlement-consumption-period-hint settlement-consumption-error-${idx}` : "settlement-consumption-period-hint"}
                        disabled={consumptionLoading || actionLoading}
                        value={m.consumption ?? ""}
                        aria-invalid={consumptionInvalid(m)}
                        onChange={(e) => {
                          const value = e.target.value;
                          const next = [...unitMetrics];
                          next[idx] = {
                            ...m,
                            consumption: value,
                          };
                          setUnitMetrics(next);
                          setManualConsumptionIds(previous => {
                            const updated = new Set(previous);
                            if (value) updated.add(m.unit_id); else updated.delete(m.unit_id);
                            return updated;
                          });
                        }}
                      />
                      {consumptionInvalid(m) && <small id={`settlement-consumption-error-${idx}`} role="alert" className="error-text block">{quantityMessage(consumptionLabel(m.unit_id), ANY_DECIMALS)}</small>}
                      {consumptionSuggestions.filter(source => source.unit_id === m.unit_id).map(source =>
                        <small key={source.unit_id} className="block">
                          {source.start_reading && source.end_reading
                            ? `Zählerbasis: ${formatDecimal(source.start_reading.value)} (${formatDate(source.start_reading.reading_date)}) → ${formatDecimal(source.end_reading.value)} (${formatDate(source.end_reading.reading_date)}), jeweils ±31 Tage. ${manualConsumptionIds.has(m.unit_id) ? "Handwert wird verwendet." : "Wird bei Berechnung frisch geprüft."}`
                            : source.reason}
                          {source.start_reading && source.end_reading && source.reason && ` ${source.reason}`}
                        </small>)}
                    </label>
                  )}
                  {run?.status !== "draft" && m.person_count !== null && (
                    <label>
                      <span><BreakableText>{`Personenzahl (${getUnitLabel(m.unit_id)})`}</BreakableText></span>
                      <input
                        type="number"
                        min="0"
                        step="1"
                        placeholder="0"
                        aria-describedby="settlement-person-period-hint"
                        value={m.person_count ?? ""}
                        onChange={(e) => {
                          const next = [...unitMetrics];
                          next[idx] = {
                            ...m,
                            person_count: e.target.value
                              ? parseInt(e.target.value, 10)
                              : undefined,
                          };
                          setUnitMetrics(next);
                        }}
                      />
                    </label>
                  )}
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    );
  }

  // --- Rendering ---

  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (error || !run || run.id !== runId || !context) return (
    <div className="today settlement-journey settlement-detail">
      <p><ListBackLink to="/abrechnungen" className="link">&larr; Alle Abrechnungen</ListBackLink></p>
      <h1>Betriebskostenabrechnung</h1>
      <ListState flush loading={false} error={error ?? "Abrechnung nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const replacementStatus = replacement?.id === run.superseded_by_id ? replacement?.status : undefined;
  return (
    <div className="today settlement-journey settlement-detail">
      <p>
        <ListBackLink to="/abrechnungen" className="link">
          &larr; Alle Abrechnungen
        </ListBackLink>
      </p>

      <h1>
          Betriebskostenabrechnung{" "}
          <span
            className={`badge ${STATUS_CSS[run.status] ?? ""}`}
          >
            {STATUS_LABELS[run.status] ?? "Unbekannter Status"}
          </span>
        </h1>

      {corrected.some(item => item.id === run.id) && <CorrectionGroupSuccess runs={corrected} label={correctionLabel} />}
      <SettlementContext context={context} propertyId={run.property_id} />
      {isDraft && <Notice tone="info">{run.lines.length > 0 ? "Die gespeicherte Berechnung steht unten zur Prüfung bereit." : "Eine Berechnung steht noch aus."}</Notice>}

      {isFinalized && run.id === runId && <MailDispatch kind="settlement" documentId={run.id} />}

      {/* GoBD notice for finalized runs */}
      {isFinalized && (
        <Notice tone="warning">
          <div className="grid gap-2"><p><strong>GoBD:</strong> Diese Abrechnung ist finalisiert und
          unveränderbar. Änderungen sind nur als Korrekturabrechnung
          (Storno/Neu) möglich.</p>
          {run.snapshot_sha256 && (
            <div className="break-all">
              Snapshot SHA-256:{" "}
              <code>
                {run.snapshot_sha256}
              </code>
            </div>
          )}
          </div>
        </Notice>
      )}

      {/* Superseded notice */}
      {run.superseded_by_id && (
        <Notice tone="info">
          {replacementStatus === "finalized" ? "Diese Abrechnung wurde ersetzt durch die "
            : replacementStatus === "draft" ? "Für diese Abrechnung wird eine " : "Für diese Abrechnung gibt es eine "}
          <Link
            to={`/abrechnungen/${run.superseded_by_id}`}
            className="link underline"
          >
            Korrekturabrechnung
          </Link>
          {replacementStatus === "draft" ? " vorbereitet." : "."}
        </Notice>
      )}

      {/* Overview card */}
      <div className="card">
        <h2>Übersicht</h2>
        <DataTable aria-label="Übersicht">
          <tbody>
            <tr>
              <th scope="row">Abrechnungstyp</th>
              <td>{runLabel(run.run_type)}</td>
            </tr>
            <tr>
              <th scope="row"><BreakableText>{advanceSummaryLabel}</BreakableText></th>
              <td>
                <div className="grid gap-2 [&>*]:!my-0">
                  <div><span className="tabular-nums">
                  {run.advance_payments_total != null ? formatMoney(centsFromDecimal(run.advance_payments_total)) : "—"}
                </span>{" "}
                <span className="muted">
                  ({originLabel(run.advance_payments_source)})
                </span></div>
                {isDraft && canWrite && !editingAdvance && (<>
                  <div className="actions">
                    <button
                      className="btn btn--small"
                      onClick={() => { setAdvanceErrors({ operating: false, heating: false }); setEditingAdvance(true); }}
                    >
                      Ändern
                    </button>
                    <button
                      className="btn btn--small"
                      onClick={handleDeriveAdvance}
                      disabled={actionLoading}
                      aria-describedby="settlement-derive-hint"
                    >
                      Aus Zahlungen ableiten
                    </button>
                  </div>
                  <p id="settlement-derive-hint" className="muted">Beide Vorauszahlungssummen aus erfassten NK- und HK-Zahlungen ableiten.</p>
                </>)}
                </div>
              </td>
            </tr>
            {!singleAdvanceBlock && <tr><th scope="row">Heizkosten-Vorauszahlungen</th><td>
              <span className="tabular-nums">{run.heating_advance_payments_total != null ? formatMoney(centsFromDecimal(run.heating_advance_payments_total)) : "—"}</span>{" "}
              <span className="muted">({originLabel(run.heating_advance_payments_source)})</span>
            </td></tr>}
            {run.total_cost != null && (
              <tr>
                <th scope="row">Gesamtkosten</th>
                <td>
                  <span className="tabular-nums">{formatMoney(centsFromDecimal(run.total_cost))}</span>
                </td>
              </tr>
            )}
            {run.balance != null && (
              <tr>
                <th scope="row">{settlementResult(run.balance).word}</th>
                <td>{settlementResult(run.balance).amount}</td>
              </tr>
            )}
            {run.finalized_at && (
              <tr>
                <th scope="row">Finalisiert am</th>
                <td>{formatDateTime(run.finalized_at)}</td>
              </tr>
            )}
          </tbody>
        </DataTable>
      </div>

      {run.id === runId && isFinalized && !run.superseded_by_id && run.run_type === "BK_MIETER" && (
        <AdvanceProposalSection key={run.id} runId={run.id} periodEnd={run.period_end} />
      )}

      {/* Advance payment edit */}
      {editingAdvance && isDraft && canWrite && (
        <div className="card">
          <h2>Vorauszahlungssummen ändern</h2>
          <div className="form-grid [&>*]:!my-0">
            <label>
              Betriebskosten-Vorauszahlung (EUR)
              <input
                type="text"
                inputMode="decimal"
                placeholder="700,00"
                value={advanceValue}
                aria-invalid={advanceErrors.operating}
                aria-describedby={advanceErrors.operating ? "operating-advance-error" : undefined}
                onChange={(e) => setAdvanceValue(e.target.value)}
              />
            </label>
            <label>Heizkosten-Vorauszahlung (EUR)
              <input type="text" inputMode="decimal" value={heatingAdvanceValue}
                aria-invalid={advanceErrors.heating}
                aria-describedby={advanceErrors.heating ? "heating-advance-error" : undefined}
                onChange={(e) => setHeatingAdvanceValue(e.target.value)} />
            </label>
            {advanceErrors.operating && <p id="operating-advance-error" role="alert" className="error-text">Bitte geben Sie die Betriebskosten-Vorauszahlung als gültigen EUR-Betrag ein.</p>}
            {advanceErrors.heating && <p id="heating-advance-error" role="alert" className="error-text">Bitte geben Sie die Heizkosten-Vorauszahlung als gültigen EUR-Betrag ein.</p>}
            <div className="actions form-full-width">
              <button
                className="btn btn--primary"
                onClick={handleSaveAdvance}
                disabled={actionLoading}
              >
                {actionLoading ? "Speichern…" : "Speichern"}
              </button>
              <button
                className="btn"
                onClick={() => setEditingAdvance(false)}
              >
                Abbrechen
              </button>
            </div>
          </div>
        </div>
      )}

      {isDraft && canWrite && heatingOptions.length > 0 && <HeatingInputs options={heatingOptions} configs={heatingConfigs}
        onChange={setHeatingConfigs} candidates={heatingCandidates} disabled={actionLoading} />}
      {isDraft && canWrite && commercialOptions.length > 0 && units.some(unit => unit.property_id === run.property_id && unit.usage_type === 'GEWERBE')
        && <CommercialPreallocationInputs options={commercialOptions} rules={commercialRules} onChange={updateCommercialRule}
          disabled={actionLoading} attempted={commercialAttempted} />}
      {isDraft && canWrite && heatingBlocked && <p>Interne Heizkosten: gültige Angaben und passende, vollständig geladene Zeiträume sind vor Berechnen, Vorschau und Finalisieren erforderlich.</p>}

      {/* Structured inputs (draft only) */}
      {isDraft && canWrite && hasStructuredInputs && (
        <>
          <div>
            <button
              className="btn"
              onClick={() => setShowInputs(!showInputs)}
            >
              {showInputs
                ? "Strukturierte Eingaben ausblenden"
                : "Strukturierte Eingaben anzeigen"}
            </button>
          </div>
          {showInputs && renderStructuredInputs()}
        </>
      )}

        {run.status === "draft" && canWrite && <FinancialCoverageReview kind="settlement" subjectId={run.id} values={{ advance_payments_total: run.advance_payments_total, advance_payments_source: run.advance_payments_source, heating_advance_payments_total: run.heating_advance_payments_total, heating_advance_payments_source: run.heating_advance_payments_source }} />}
      {/* Action buttons; a refusal shows up here, where the click was made, not at the top of a long page. */}
      <div className="grid gap-4 [&>*]:!my-0" role="group" aria-label="Abrechnung bearbeiten">
        {isDraft && canWrite && <Notice tone="info"><p id="settlement-finalize-note">Berechnen speichert die Berechnung im Entwurf. Vorschau zeigt eine ungespeicherte Berechnung. {FINALIZATION_NOTICE}</p></Notice>}
        {actionError && (
          <Notice tone="error">
            <div className="grid gap-2">
              <p><strong>Fehler:</strong> <BreakableText>{actionError}</BreakableText></p>
              {correctiveStep(actionErrorCode)}
            </div>
          </Notice>
        )}
        {consumptionBlocked && consumptionError && (
          <Notice tone="error">
            <div className="grid gap-2">
              <p><strong>Berechnen, Vorschau und Finalisieren sind gesperrt, solange die Zählerbasis nicht geladen ist.</strong>{" "}
              {consumptionError}</p>
              {correctiveStep(consumptionErrorCode)}
              <button type="button" className="btn" onClick={handleConsumptionRetry}>Zählerbasis erneut laden</button>
            </div>
          </Notice>
        )}
        {isDraft && canWrite && (
          <>
            <div className="actions">
              <button
                className="btn"
                onClick={handleCompute}
                disabled={actionLoading || consumptionBlocked || heatingBlocked}
              >
                {actionLoading ? "Berechnen…" : "Berechnen"}
              </button>
              <button
                className="btn"
                onClick={handlePreview}
                disabled={actionLoading || consumptionBlocked || heatingBlocked}
              >
                Vorschau
              </button>
              <button
                className="btn btn--primary"
                onClick={handleFinalize}
                disabled={actionLoading || consumptionBlocked || heatingBlocked}
                aria-describedby="settlement-finalize-note"
              >
                Finalisieren
              </button>
              {run.run_type === "BK_MIETER" && <SettlementCorrectionGroup key={run.id} run={run} disabled={actionLoading || deleting || consumptionBlocked || heatingBlocked}
                label={correctionLabel} leases={leases} costs={costEntries} costLabel={id => costLabel(id)} notice={FINALIZATION_NOTICE}
                manual={manualAmounts} external={externalAmounts} onSuccess={items => { clearActionError(); setCorrected(items); reload(); }} />}
              {canDelete && (
                <button className="btn btn--danger" onClick={handleDelete} disabled={actionLoading || deleting}>
                  {deleting ? "Wird gelöscht…" : "Entwurf löschen"}
                </button>
              )}
            </div>
            {run.delete_restriction && (
              <p className="muted">{run.delete_restriction.message}</p>
            )}
          </>
        )}
        {isFinalized && !run.superseded_by_id && (
          <div className="actions">
            <button
              className="btn btn--primary"
              onClick={handleDownloadPdf}
            >
              PDF herunterladen
            </button>
            {canWrite && <button
              className="btn"
              onClick={handleCorrection}
              disabled={actionLoading}
            >
              Korrekturabrechnung erstellen
            </button>}
          </div>
        )}
      </div>

      {/* Preview result */}
      {showPreview && previewRun && (
        <section aria-label="Vorschau (nicht gespeichert)"
          className="card">
          <Notice tone="info"><h2>Vorschau (nicht gespeichert)</h2></Notice>
          <DataTable aria-label="Vorschau">
            <tbody>
              <tr>
                <th scope="row">Gesamtkosten</th>
                <td>
                  <span className="tabular-nums">{previewRun.total_cost != null ? formatMoney(centsFromDecimal(previewRun.total_cost)) : "—"}</span>
                </td>
              </tr>
              <tr>
                <th scope="row">{settlementResult(previewRun.balance).word}</th>
                <td>
                  <span className="tabular-nums">{settlementResult(previewRun.balance).amount}</span>
                </td>
              </tr>
            </tbody>
          </DataTable>
          {renderLines(previewRun.lines, "preview")}
          <div className="actions">
            <button
              className="btn"
              onClick={() => { setShowPreview(false); setEvidence(null); }}
            >
              Vorschau schließen
            </button>
          </div>
        </section>
      )}

      {!!run.vacancy_attribution?.length && <section className="card" aria-label="Leerstand – Eigentümeranteile">
        <h2>Leerstand – Eigentümeranteile</h2>
        <p className="muted">Aus der gespeicherten Berechnung. Diese Anteile verbleiben beim Eigentümer.</p>
        <ul className="grid gap-4">{run.vacancy_attribution.map((share, index) => <li key={index} className="grid gap-2">
          <strong><BreakableText>{`Einheit ${share.unit_number} · ${share.cost_label}`}</BreakableText></strong>
          <div>{share.person_days.toLocaleString('de-DE')} {share.person_days === 1 ? "Personentag" : "Personentage"} · {share.days.toLocaleString('de-DE')} {share.days === 1 ? "Tag" : "Tage"}</div>
          <div className="font-semibold tabular-nums">{formatMoney(centsFromDecimal(share.amount))} (Eigentümer)</div>
        </li>)}</ul>
      </section>}

      {/* Computed lines (persisted) */}
      <section className="card" aria-label={isFinalized ? "Abrechnungsergebnis" : "Gespeicherte Berechnung"}>
        <h2 ref={savedResultHeading} tabIndex={-1}>
          {isFinalized
            ? "Abrechnungsergebnis"
            : "Gespeicherte Berechnung"}
        </h2>
        {run.lines.length === 0 ? (
          <ListState loading={false} error={null} empty={isDraft ? "Noch keine Berechnung gespeichert." : "Keine Positionen vorhanden."} />
        ) : (
          renderLines(run.lines, "saved")
        )}
      </section>
    </div>
  );
}
