import { categoryLabel } from "../lib/domainLabels";
import { Select } from "../components/ui/select";
import { DocumentAddressees } from "../components/DocumentAddressees";
import { FinancialCoverageReview } from "../components/FinancialCoverageReview";
import { HausgeldBooking } from "../components/HausgeldBooking";
/**
 * Wirtschaftsplan detail (M4): planned-cost editor, compute (per-owner monthly
 * Hausgeld), finalize, PDF, correction.
 */
import { useEffect, useState, useCallback, useContext, useRef } from "react";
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
import { ApiError } from "../api/client";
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
  const [actionError, setActionError] = useState<string | null>(null);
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
      .catch((err) => { if (current) setError(err instanceof ApiError ? (err.status === 401 ? "Nicht authentifiziert." : err.message) : String(err)); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [planId]);

  useEffect(() => reload(), [reload]);

  // The message sits above "Übersicht", out of view of the buttons that raise it.
  useEffect(() => {
    if (actionError) actionErrorCard.current?.scrollIntoView?.({ block: "nearest" });
  }, [actionError]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? id.slice(0, 8);
  }
  function ownerName(opId: string | null): string {
    if (!opId) return "—";
    const op = ownerProfiles.find((o) => o.id === opId);
    const per = op ? persons.find((p) => p.id === op.person_id) : undefined;
    if (!per) return opId.slice(0, 8);
    return [per.first_name, per.last_name].filter(Boolean).join(" ") || "—";
  }
  function unitLabel(unitId: string | null): string {
    if (!unitId) return "Einheit nicht zugeordnet";
    const unit = units.find(u => u.id === unitId);
    if (!unit?.number.trim()) return `Einheit (Bezeichnung nicht verfügbar; ID: ${unitId})`;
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
      setActionError(err instanceof ApiError ? err.message : String(err));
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
    if (!window.confirm("Wirtschaftsplan finalisieren? Danach unveränderbar (GoBD); Änderung nur als Korrektur.")) return;
    await run(() => finalizeEconomicPlan(planId, request));
  }

  async function handleCorrection() {
    if (!planId) return;
    if (!window.confirm("Korrektur-Wirtschaftsplan anlegen? Der bestehende Plan bleibt erhalten.")) return;
    setBusy(true);
    try {
      const n = await createEconomicPlanCorrection(planId);
      navigate(`/wirtschaftsplaene/${n.id}`);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <p>Lade…</p>;
  if (!plan) return <p className="error-text">{error ?? "Wirtschaftsplan nicht gefunden."}</p>;

  const editor = buildRequest();
  const ownerLines = plan.lines.filter((l) => l.owner_profile_id);
  const costLines = plan.lines.filter((l) => !l.owner_profile_id);

  return (
    <div>
      <p style={{ marginBottom: "0.5rem" }}>
        <Link to="/wirtschaftsplaene" className="link">&larr; Alle Wirtschaftspläne</Link>
      </p>
      <h1 style={{ marginTop: 0 }}>
        Wirtschaftsplan {plan.plan_year}{" "}
        <span className={`badge ${STATUS_CSS[plan.status] ?? ""}`} style={{ verticalAlign: "middle" }}>
          {STATUS_LABELS[plan.status] ?? plan.status}
        </span>
      </h1>
      <p>{hausgeldDueDayLabel(plan.monthly_due_day)}</p>
      <p className="muted">{HAUSGELD_DUE_DATE_RULE}</p>

      {actionError && (
        <div ref={actionErrorCard} className="card" style={{ marginBottom: "1rem", background: "#ffebee", borderColor: "#ef9a9a" }}>
          <strong>Fehler:</strong> {actionError}
        </div>
      )}

      {isFinalized && (
        <div className="card" style={{ marginBottom: "1rem", background: "#fff8e1", borderColor: "#ffcc02" }}>
          <strong>GoBD:</strong> Finalisiert und unveränderbar. Änderungen nur als Korrektur.
          {plan.snapshot_sha256 && (
            <div style={{ marginTop: "0.5rem", fontSize: "14px" }}>Snapshot SHA-256: <code className="break-all">{plan.snapshot_sha256}</code></div>
          )}
        </div>
      )}
      {plan.superseded_by_id && (
        <div className="card" style={{ marginBottom: "1rem", background: "#f3e5f5", borderColor: "#ce93d8" }}>
          Ersetzt durch <Link to={`/wirtschaftsplaene/${plan.superseded_by_id}`} className="link">Korrektur</Link>.
        </div>
      )}

      <DocumentAddressees addressees={plan.addressees} />

      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Übersicht</h2>
        <table className="info-table"><tbody>
          <tr><td>Objekt</td><td><Link to={`/objekte/${plan.property_id}`} className="link">{propName(plan.property_id)}</Link></td></tr>
          <tr><td>Zeitraum</td><td>{formatDate(plan.period_start)} bis {formatDate(plan.period_end)}</td></tr>
          {!needsRecompute && <tr><td>Rücklagenzuführung</td><td style={{ fontFamily: "var(--mono)" }}>{formatMoney(centsFromDecimal(plan.reserve_contribution_total))}</td></tr>}
          <tr><td>Engine-Version</td><td><code>{plan.engine_version}</code></td></tr>
          {plan.finalized_at && <tr><td>Finalisiert am</td><td>{formatDateTime(plan.finalized_at)}</td></tr>}
        </tbody></table>
      </div>

      {isDraft && canWrite && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2>Geplante Kosten</h2>
          <div className="max-sm:-mx-4 max-sm:[&_tr>*:first-child]:pl-2" style={{ overflowX: "auto" }}>
            <table className="data-table pinned-actions">
              <thead><tr><th>Kategorie</th><th>Verteilerschlüssel</th><th>Geplant (Jahr)</th><th></th></tr></thead>
              <tbody>
                {rows.map((r, idx) => (
                  <tr key={idx}>
                    <td>
                      <Select className="planned-cost-category" aria-label={`Kategorie ${idx + 1}`} value={r.category_code} onChange={(e) => setRow(idx, e.target.value)}>
                        <option value="">-- Kategorie --</option>
                        {r.category_code && !categories.some(c => c.code === r.category_code && (!r.category_id || c.id === r.category_id)) && (
                          <option value={r.category_code} disabled>{r.category_code} {r.label} (historische Kategorie · {r.category_id})</option>
                        )}
                        {categories.filter(c => c.code !== r.category_code || !r.category_id || c.id === r.category_id).map((c) => <option key={c.id} value={c.code}>{categoryLabel(c)}</option>)}
                      </Select>
                      {r.category_id && <div>{r.label} · Kategorie-ID: {r.category_id}</div>}
                    </td>
                    <td>{r.distribution_key}</td>
                    <td>
                      <input aria-label={positionLabel(r)} type="text" inputMode="decimal" placeholder="700,00" value={r.planned_amount}
                        aria-invalid={amountError?.field === positionLabel(r)}
                        aria-describedby={amountError?.field === positionLabel(r) ? "economic-plan-amount-error" : undefined}
                        onChange={(e) => { setAmountError(null); setRowAmount(idx, e.target.value); }} />
                    </td>
                    <td><button className="btn btn--small" onClick={() => removeRow(idx)}>×</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ marginTop: "0.5rem" }}>
            <button className="btn btn--small" onClick={addRow}>+ Position</button>
          </div>
          <div className="form-grid" style={{ marginTop: "1rem" }}>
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
          {needsRecompute && <p role="status">Die Berechnung passt nicht zu den aktuellen Eingaben. Bitte vor dem Finalisieren neu berechnen.</p>}
          <div className="form-actions" style={{ marginTop: "1rem" }}>
            <button className="btn btn--primary" disabled={busy} onClick={handleCompute}>
              {busy ? "Berechnen…" : "Berechnen"}
            </button>
            <button className="btn btn--primary" style={{ background: "#2e7d32", borderColor: "#2e7d32" }} disabled={busy || needsRecompute} onClick={handleFinalize}>
              Finalisieren
            </button>
          </div>
        </div>
      )}

      {isFinalized && !plan.superseded_by_id && (
        <div className="actions" style={{ marginBottom: "1.5rem" }}>
          <button className="btn btn--primary" onClick={() => planId && window.open(economicPlanPdfUrl(planId), "_blank")}>PDF herunterladen</button>
          <button className="btn" disabled={busy} onClick={handleCorrection}>Korrektur erstellen</button>
        </div>
      )}

      {isFinalized && !plan.superseded_by_id && canWrite && <HausgeldBooking plan={plan} ownerLabel={ownerName} unitLabel={unitLabel} />}

      {!needsRecompute && ownerLines.length > 0 && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2>Hausgeld-Vorschüsse je Eigentümer</h2>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead><tr><th>Eigentümer / Einheit</th><th>Anteilsbasis</th><th style={{ textAlign: "right" }}>{planAdvanceLabel(plan.period_start, plan.period_end)}</th><th style={{ textAlign: "right" }}>monatlich</th></tr></thead>
              <tbody>
                {ownerLines.map((l: EconomicPlanLine) => (
                  <tr key={l.id}>
                    <td className="whitespace-normal">
                      <div>{ownerName(l.owner_profile_id)}</div>
                      <div className="break-words text-sm text-muted-foreground">{unitLabel(l.unit_id)}</div>
                    </td>
                    <td style={{ fontFamily: "var(--mono)" }}>
                      {l.distribution_base_share != null && l.distribution_base_total != null ? formatMeaFraction(l.distribution_base_share, l.distribution_base_total) : "—"}
                    </td>
                    <td className="whitespace-nowrap" style={{ fontFamily: "var(--mono)", textAlign: "right" }}>{formatMoney(centsFromDecimal(l.planned_amount))}</td>
                    <td className="whitespace-nowrap" style={{ fontFamily: "var(--mono)", textAlign: "right", fontWeight: 600 }}>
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
            </table>
          </div>
        </div>
      )}

      {!needsRecompute && costLines.length > 0 && (
        <div className="card">
          <h2>Geplante Kosten (berechnet)</h2>
          <div className="overflow-x-auto">
            <table className="data-table">
              <thead><tr><th>Position</th><th>Verteilerschlüssel</th><th style={{ textAlign: "right" }}>Geplant</th></tr></thead>
              <tbody>
                {costLines.map((l) => (
                  <tr key={l.id}>
                    <td className="whitespace-normal">{l.label}{l.note ? <div style={{ fontSize: "14px", color: "var(--text-muted)", fontStyle: "italic" }}>{l.note}</div> : null}</td>
                    <td>{l.distribution_key ?? "—"}</td>
                    <td className="whitespace-nowrap" style={{ fontFamily: "var(--mono)", textAlign: "right" }}>{formatMoney(centsFromDecimal(l.planned_amount))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
