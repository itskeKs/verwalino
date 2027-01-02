import { useConfirm } from "../components/ui/useConfirm";
import { DataTable } from "../components/ui/table";
import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { headerRow } from "../lib/utils";
import { categoryLabel, distributionLabel } from "../lib/domainLabels";
import { Select } from "../components/ui/select";
import { DocumentAddressees } from "../components/DocumentAddressees";
import { PlanPeriodRefusal } from "../components/ExistingPlanNotice";
import { FinancialCoverageReview } from "../components/FinancialCoverageReview";
import { HausgeldBooking } from "../components/HausgeldBooking";
import { personName } from "../lib/personName";
/**
 * Wirtschaftsplan detail (M4): planned-cost editor, compute (per-owner monthly
 * Hausgeld), finalize, PDF, correction.
 */
import { useEffect, useState, useCallback, useContext, useRef, type ReactNode } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import {
  getEconomicPlan,
  computeEconomicPlan,
  finalizeEconomicPlan,
  createEconomicPlanCorrection,
  economicPlanPdfUrl,
  listProperties,
  listCostCategories,
  listOwnerProfiles,
  listPersons,
  listUnits,
} from "../api/endpoints";
import type {
  EconomicPlan,
  EconomicPlanLine,
  PlannedCostIn,
  Property,
  CostCategory,
  OwnerProfile,
  Person,
  Unit,
} from "../api/types";
import { AuthCtx } from "../auth/useAuth";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { hausgeldInstallmentRuns } from "../lib/hausgeldInstallments";
import { formatMeaFraction } from "../lib/mea";
import { amountInputValue, amountReader, parseGermanAmount, type AmountRefusal } from "../lib/germanAmount";
import { HAUSGELD_DUE_DATE_RULE, hausgeldDueDayLabel } from "../lib/hausgeldDueDate";
import { planAdvanceLabel } from "../lib/planPeriod";

const STATUS_LABELS: Record<string, string> = { draft: "Entwurf", finalized: "Finalisiert" };
const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };

interface CostRow {
  category_code: string;
  label: string;
  planned_amount: string;
  distribution_key: string;
  cost_group: string;
  category_id: string | null;
}

function editableRows(stored: NonNullable<EconomicPlan["draft_inputs"]>): CostRow[] {
  return stored.planned_costs.map(row => ({
    category_code: row.category_code,
    label: row.label,
    planned_amount: amountInputValue(row.planned_amount),
    distribution_key: row.distribution_key ?? "MEA",
    cost_group: row.cost_group ?? "UMLAGEFAEHIG",
    category_id: row.category_id ?? null,
  }));
}

const RESERVE_LABEL = "Rücklagenzuführung (Jahr)";
const positionLabel = (row: { label: string }) => `${row.label || "Position"} – Jahresbetrag`;

function comparableCostAmount(text: string): string {
  // Match the attested decimal string without rounding or changing the request.
  const value = parseGermanAmount(text) ?? text;
  const match = /^(-?)([0-9]+)(?:\.([0-9]+))?$/.exec(value);
  if (!match) return value;
  const [, sign, whole, fraction = ""] = match;
  const significantFraction = fraction.replace(/0+$/, "");
  return sign + whole.replace(/^0+(?=[0-9])/, "") + (significantFraction ? `.${significantFraction}` : "");
}

function calculationKey(rows: CostRow[], reserve: string) {
  return JSON.stringify([
    rows.map(row => ({ ...row, planned_amount: comparableCostAmount(row.planned_amount) })),
    parseGermanAmount(reserve) ?? reserve,
  ]);
}

export function EconomicPlanDetailPage() {
  const confirm = useConfirm();
  const { planId } = useParams<{ planId: string }>();
  const navigate = useNavigate();
  const auth = useContext(AuthCtx);
  const canWrite = !!auth && !auth.loading && (auth.session?.role === "OWNER_ADMIN" || auth.session?.role === "CLERK");
  const [plan, setPlan] = useState<EconomicPlan | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [categories, setCategories] = useState<CostCategory[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [rows, setRows] = useState<CostRow[]>([]);
  const [reserve, setReserve] = useState("");
  const [computedKey, setComputedKey] = useState<string | null>(null);
  const [amountError, setAmountError] = useState<AmountRefusal | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ReactNode>(null);
  const actionErrorCard = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);

  const isDraft = plan?.status === "draft";
  const isFinalized = plan?.status === "finalized";
  const needsRecompute = canWrite && isDraft && plan.lines.length > 0 &&
    calculationKey(rows, reserve) !== computedKey;

  const reload = useCallback(() => {
    if (!planId) return;
    let current = true;
    setLoading(true);
    setError(null);
    // A link to another plan keeps this page mounted: the refusal belongs to the plan it was raised on.
    setActionError(null);
    Promise.all([
      getEconomicPlan(planId).then(async pl => ({ pl, units: await listUnits(pl.property_id).catch(() => []) })),
      listProperties(), listCostCategories(), listOwnerProfiles(), listPersons(),
    ])
      .then(([{ pl, units }, pr, c, op, per]) => {
        if (!current) return;
        setPlan(pl);
        setProperties(pr);
        setCategories(c);
        setOwnerProfiles(op);
        setPersons(per);
        setUnits(units);
        // Hydrate only on route load, never from compute/finalize action responses.
        const stored = pl.status === "draft" ? pl.draft_inputs : null;
        const savedRows = stored ? editableRows(stored) : [];
        const storedReserve = stored?.reserve_contribution_total ?? pl.reserve_contribution_total;
        const savedReserve = amountInputValue(storedReserve);
        setRows(savedRows);
        setReserve(savedReserve);
        setComputedKey(stored && pl.lines.length > 0 ? calculationKey(savedRows, savedReserve) : null);
        setAmountError(null);
      })
      .catch((err) => { if (current) setError(err instanceof ApiError && err.status === 401 ? "Nicht authentifiziert." : errorMessage(err)); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [planId]);

  useEffect(() => reload(), [reload]);

  // The message sits above "Übersicht", out of view of the buttons that raise it.
  useEffect(() => {
    if (actionError) actionErrorCard.current?.scrollIntoView?.({ block: "nearest" });
  }, [actionError]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? "—";
  }
  function ownerName(opId: string | null): string {
    if (!opId) return "—";
    const op = ownerProfiles.find((o) => o.id === opId);
    return personName(persons.find((p) => p.id === op?.person_id));
  }
  function unitLabel(unitId: string | null): string {
    if (!unitId) return "Einheit nicht zugeordnet";
    const unit = units.find(u => u.id === unitId);
    if (!unit?.number.trim()) return "Einheit (Bezeichnung nicht verfügbar)";
    return `Einheit ${unit.number}${unit.location ? ` – ${unit.location}` : ""}`;
  }

  function addRow() {
    setRows([...rows, { category_code: "", label: "", planned_amount: "", distribution_key: "MEA", cost_group: "UMLAGEFAEHIG", category_id: null }]);
  }
  function setRow(idx: number, code: string) {
    const cat = categories.find((c) => c.code === code);
    const next = [...rows];
    next[idx] = {
      ...next[idx],
      category_code: code,
      label: cat?.label ?? code,
      distribution_key: cat?.owner_distribution_key_default ?? "MEA",
      cost_group: cat?.cost_group ?? "UMLAGEFAEHIG",
      category_id: cat?.id ?? null,
    };
    setRows(next);
  }
  function setRowAmount(idx: number, amount: string) {
    const next = [...rows];
    next[idx] = { ...next[idx], planned_amount: amount };
    setRows(next);
  }
  function removeRow(idx: number) {
    setAmountError(null);
    setRows(rows.filter((_, i) => i !== idx));
  }

  function buildRequest() {
    const amounts = amountReader();
    const planned_costs: PlannedCostIn[] = rows.map((r) => ({
      category_code: r.category_code,
      label: r.label,
      planned_amount: amounts.required(positionLabel(r), r.planned_amount),
      distribution_key: r.distribution_key,
      cost_group: r.cost_group,
      category_id: r.category_id,
    }));
    const reserve_contribution_total = amounts.required(RESERVE_LABEL, reserve, { nonNegative: true });
    return { request: { planned_costs, reserve_contribution_total }, refusal: amounts.refusal };
  }

  async function run(fn: () => Promise<EconomicPlan>, submittedKey?: string) {
    if (!canWrite || busy) return;
    setBusy(true);
    setActionError(null);
    try {
      setPlan(await fn());
      if (submittedKey !== undefined) setComputedKey(submittedKey);
    } catch (err) {
      // A refused calculation discards the draft's stored result on the server: show what it holds now.
      const stored = planId ? await getEconomicPlan(planId).catch(() => null) : null;
      if (stored) setPlan(stored);
      setActionError(err instanceof ApiError && err.code === "plan_period_conflict"
        ? <PlanPeriodRefusal error={err} /> : errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  /** The request of the editor, or null after showing which amount is no amount: nothing is sent then. */
  function checkedRequest() {
    const { request, refusal } = buildRequest();
    setAmountError(refusal);
    if (refusal) setActionError(null);
    return refusal ? null : request;
  }

  async function handleCompute() {
    const request = checkedRequest();
    if (!planId || !request) return;
    // The response can canonicalize amounts and the editor may change while it is pending.
    const submittedKey = calculationKey(rows, request.reserve_contribution_total);
    await run(() => computeEconomicPlan(planId, request), submittedKey);
  }

  async function handleFinalize() {
    if (!planId || needsRecompute) return;
    const request = checkedRequest();
    if (!request) return;
    if (!await confirm({
      title: "Wirtschaftsplan finalisieren?",
      description: "Danach unveränderbar (GoBD); Änderung nur als Korrektur.",
      action: "Finalisieren",
      destructive: true,
    })) return;
    await run(() => finalizeEconomicPlan(planId, request));
  }

  async function handleCorrection() {
    if (!planId) return;
    if (!await confirm({
      title: "Korrektur-Wirtschaftsplan anlegen?",
      description: "Der bestehende Plan bleibt erhalten.",
      action: "Korrektur anlegen",
    })) return;
    setBusy(true);
    try {
      const n = await createEconomicPlanCorrection(planId);
      navigate(`/wirtschaftsplaene/${n.id}`);
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  const back = <p><Link to="/wirtschaftsplaene" className="list-back-link link">&larr; Alle Wirtschaftspläne</Link></p>;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!plan) return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      {back}
      <h1>Wirtschaftsplan</h1>
      <ListState flush loading={false} error={error ?? "Wirtschaftsplan nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const editor = buildRequest();
  const ownerLines = plan.lines.filter((l) => l.owner_profile_id);
  const costLines = plan.lines.filter((l) => !l.owner_profile_id);

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      {back}
      <div className={headerRow}>
        <h1>
          Wirtschaftsplan {plan.plan_year}{" "}
          <span className={`badge align-middle ${STATUS_CSS[plan.status] ?? ""}`}>
            {STATUS_LABELS[plan.status] ?? "Unbekannter Status"}
          </span>
        </h1>
        {isFinalized && !plan.superseded_by_id && (
          <div className="actions">
            <button className="btn btn--primary" onClick={() => planId && window.open(economicPlanPdfUrl(planId), "_blank")}>PDF herunterladen</button>
            <button className="btn" disabled={busy} onClick={handleCorrection}>Korrektur erstellen</button>
          </div>
        )}
      </div>
      <p>{hausgeldDueDayLabel(plan.monthly_due_day)}</p>
      <p className="muted">{HAUSGELD_DUE_DATE_RULE}</p>

      {actionError && (
        <div ref={actionErrorCard} tabIndex={-1} className="weg-action-error">
          <Notice tone="error">
            <strong>Fehler:</strong> {actionError}
          </Notice>
        </div>
      )}

      {isFinalized && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Finalisiert und unveränderbar. Änderungen nur als Korrektur.
          {plan.snapshot_sha256 && (
            <div className="text-sm">Snapshot SHA-256: <code className="break-all">{plan.snapshot_sha256}</code></div>
          )}
        </Notice>
      )}
      {plan.superseded_by_id && (
        <Notice tone="info">
          Ersetzt durch <Link to={`/wirtschaftsplaene/${plan.superseded_by_id}`} className="link">Korrektur</Link>.
        </Notice>
      )}

      <DocumentAddressees addressees={plan.addressees} />

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Übersicht</h2>
        <DataTable><tbody>
          <tr><th scope="row">Objekt</th><td><Link to={`/objekte/${plan.property_id}`} className="link"><BreakableText>{propName(plan.property_id)}</BreakableText></Link></td></tr>
          <tr><th scope="row">Zeitraum</th><td>{formatDate(plan.period_start)} bis {formatDate(plan.period_end)}</td></tr>
          {!needsRecompute && <tr><th scope="row">Rücklagenzuführung</th><td>{formatMoney(centsFromDecimal(plan.reserve_contribution_total))}</td></tr>}
          {plan.finalized_at && <tr><th scope="row">Finalisiert am</th><td>{formatDateTime(plan.finalized_at)}</td></tr>}
        </tbody></DataTable>
      </div>

      {isDraft && canWrite && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Geplante Kosten</h2>
          {rows.length > 0 && <DataTable>
              <thead><tr><th>Kategorie</th><th>Verteilerschlüssel</th><th>Geplant (Jahr)</th><th></th></tr></thead>
              <tbody>
                {rows.map((r, idx) => (
                  <tr key={idx}>
                    <td>
                      <Select className="planned-cost-category" aria-label={`Kategorie ${idx + 1}`} value={r.category_code} onChange={(e) => setRow(idx, e.target.value)}>
                        <option value="">Kategorie wählen</option>
                        {r.category_code && !categories.some(c => c.code === r.category_code && (!r.category_id || c.id === r.category_id)) && (
                          <option value={r.category_code} disabled>{categoryLabel(r)} (historische Kategorie)</option>
                        )}
                        {categories.filter(c => c.code !== r.category_code || !r.category_id || c.id === r.category_id).map((c) => <option key={c.id} value={c.code}>{categoryLabel(c)}</option>)}
                      </Select>
                    </td>
                    <td>{distributionLabel(r.distribution_key)}</td>
                    <td>
                      <input aria-label={positionLabel(r)} className="planned-cost-amount" type="text" inputMode="decimal" placeholder="700,00" value={r.planned_amount}
                        aria-invalid={amountError?.field === positionLabel(r)}
                        aria-describedby={amountError?.field === positionLabel(r) ? "economic-plan-amount-error" : undefined}
                        onChange={(e) => { setAmountError(null); setRowAmount(idx, e.target.value); }} />
                    </td>
                    <td><button className="btn btn--small" aria-label="Position entfernen" onClick={() => removeRow(idx)}>×</button></td>
                  </tr>
                ))}
              </tbody>
            </DataTable>}
          <div className="actions">
            <button className="btn btn--small" onClick={addRow}>+ Position</button>
          </div>
          <div className="form-grid">
            <div>
              <label>
                {RESERVE_LABEL}
                <input type="text" inputMode="decimal" placeholder="700,00" value={reserve}
                  aria-invalid={amountError?.field === RESERVE_LABEL}
                  aria-describedby={amountError?.field === RESERVE_LABEL ? "economic-plan-amount-error" : undefined}
                  onChange={(e) => { setReserve(e.target.value); setAmountError(null); }} />
              </label>
            </div>
          </div>
          {amountError && <p id="economic-plan-amount-error" role="alert" className="error-text">{amountError.message}</p>}
      {plan.status === "draft" && <FinancialCoverageReview kind="economic_plan" subjectId={plan.id} values={editor.request} blocked={editor.refusal?.message} />}
          {needsRecompute && <Notice tone="warning">Die Berechnung passt nicht zu den aktuellen Eingaben. Bitte vor dem Finalisieren neu berechnen.</Notice>}
          <div className="actions">
            <button className="btn" disabled={busy} onClick={handleCompute}>
              {busy ? "Berechnen…" : "Berechnen"}
            </button>
            <button className="btn btn--primary" disabled={busy || needsRecompute} onClick={handleFinalize}>
              Finalisieren
            </button>
          </div>
        </div>
      )}

      {isFinalized && !plan.superseded_by_id && canWrite && <HausgeldBooking plan={plan} owners={ownerProfiles} ownerLabel={ownerName} unitLabel={unitLabel} />}

      {!needsRecompute && ownerLines.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Hausgeld-Vorschüsse je Eigentümer</h2>
          <DataTable>
              <thead><tr><th>Eigentümer / Einheit</th><th>Anteilsbasis</th><th className="numeric">{planAdvanceLabel(plan.period_start, plan.period_end)}</th><th className="numeric">monatlich</th></tr></thead>
              <tbody>
                {ownerLines.map((l: EconomicPlanLine) => (
                  <tr key={l.id}>
                    <td>
                      <div><BreakableText>{ownerName(l.owner_profile_id)}</BreakableText></div>
                      <div className="text-sm text-muted-foreground"><BreakableText>{unitLabel(l.unit_id)}</BreakableText></div>
                    </td>
                    <td>
                      {l.distribution_base_share != null && l.distribution_base_total != null ? formatMeaFraction(l.distribution_base_share, l.distribution_base_total) : "—"}
                    </td>
                    <td className="numeric">{formatMoney(centsFromDecimal(l.planned_amount))}</td>
                    <td className="numeric">
                      {hausgeldInstallmentRuns(l.planned_amount, plan.period_start, plan.period_end).map((run) => (
                        <div key={`${run.cents}-${run.months}`}>
                          {formatMoney(run.cents)}
                          {run.months && <span className="text-sm font-normal text-muted-foreground"> ({run.months})</span>}
                        </div>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
        </div>
      )}

      {!needsRecompute && costLines.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Geplante Kosten (berechnet)</h2>
          <DataTable>
              <thead><tr><th>Position</th><th>Verteilerschlüssel</th><th className="numeric">Geplant</th></tr></thead>
              <tbody>
                {costLines.map((l) => (
                  <tr key={l.id}>
                    <td>{l.label}{l.note ? <div className="text-sm text-muted-foreground italic">{l.note}</div> : null}</td>
                    <td>{distributionLabel(l.distribution_key)}</td>
                    <td className="numeric">{formatMoney(centsFromDecimal(l.planned_amount))}</td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
        </div>
      )}
    </div>
  );
}
