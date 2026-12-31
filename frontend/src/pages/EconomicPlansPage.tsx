import { ExistingPlanNotice } from "../components/ExistingPlanNotice";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { managementLabel, economicPlanStatusLabels as STATUS_LABELS } from "../lib/domainLabels";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Wirtschaftsplan list + create (M4). WEG/Misch properties only.
 */
import { SettlementPeriodSelect } from "../components/SettlementPeriodSelect";
import { inputClassName } from "../components/ui/input";
import { useEffect, useState, useCallback } from "react";
import { Link, useNavigate } from "react-router-dom";
import { listEconomicPlans, listProperties, createEconomicPlan } from "../api/endpoints";
import type { EconomicPlan, EconomicPlanCreate, Property } from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { amountReader } from "../lib/germanAmount";
import { PreviousPlan } from "../components/PreviousPlan";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { useAuth } from "../auth/useAuth";

const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };
const DRAFT_KEY = "economic-plan-form-draft";

type PlanFormDraft = { identity: string; form: EconomicPlanCreate; showForm: boolean };

function loadDraft(identity: string): PlanFormDraft | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { identity?: unknown; form?: EconomicPlanCreate; showForm?: unknown };
    if (parsed?.identity !== identity) return null;
    const form = parsed.form;
    if (!form || typeof form.plan_year !== "number") return null;
    return { identity, form: { ...emptyForm(), ...form }, showForm: parsed.showForm === true };
  } catch {
    return null;
  }
}

function emptyForm(): EconomicPlanCreate {
  const y = new Date().getFullYear();
  return {
    property_id: "",
    plan_year: y,
    period_start: "",
    period_end: "",
    reserve_contribution_total: "0,00",
    monthly_due_day: 1,
  };
}

export function EconomicPlansPage() {
  const navigate = useNavigate();
  const [plans, setPlans] = useState<EconomicPlan[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<EconomicPlanCreate>(emptyForm());
  const [saving, setSaving] = useState(false);
  const { session } = useAuth();
  const identity = session ? `${session.organization_id}:${session.user_id}` : null;
  const [draftApplied, setDraftApplied] = useState(false);

  useEffect(() => {
    if (draftApplied || !identity) return;
    setDraftApplied(true);
    const draft = loadDraft(identity);
    if (draft) {
      setForm(draft.form);
      setShowForm(draft.showForm);
    }
  }, [identity, draftApplied]);

  useEffect(() => {
    if (!identity) return;
    if (showForm) sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ identity, form, showForm }));
    else sessionStorage.removeItem(DRAFT_KEY);
  }, [form, showForm, identity]);

  const wegProps = properties.filter(
    (p) => p.management_type === "WEG" || p.management_type === "MISCH",
  );

  const reload = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    Promise.all([listEconomicPlans(), listProperties()])
      .then(([pl, pr]) => {
        setPlans(pl);
        setProperties(pr);
      })
      .catch((err) =>
        setLoadError(err instanceof ApiError && err.status === 401 ? "Nicht authentifiziert." : errorMessage(err)),
      )
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => reload(), [reload]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? "—";
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const amounts = amountReader();
    // The reserve is optional: nothing entered means no reserve contribution, as before.
    const reserve = amounts.optional("Rücklagenzuführung (Jahr)", form.reserve_contribution_total ?? "", "0.00");
    setError(amounts.refusal?.message ?? null);
    if (amounts.refusal) return;
    setSaving(true);
    try {
      const created = await createEconomicPlan({ ...form, reserve_contribution_total: reserve });
      setShowForm(false);
      navigate(`/wirtschaftsplaene/${created.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Wirtschaftspläne</h1>
        <button className="btn btn--primary" onClick={() => { setForm(emptyForm()); setShowForm(true); }}>
          + Neuer Wirtschaftsplan
        </button>
      </div>

      <PreviousPlan properties={wegProps} plans={plans} />

      {error && <Notice tone="error">{error}</Notice>}

      {showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neuen Wirtschaftsplan anlegen</h2>
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid [&>*]:min-w-0 [&_.ui-select]:w-full">
            <label>
              WEG-Objekt *
              <Select aria-label="WEG-Objekt *" required value={form.property_id} onChange={(e) => setForm({ ...form, accounting_scope_id: null, property_id: e.target.value })}>
                <option value="">Objekt wählen</option>
                {wegProps.map((p) => (
                  <option key={p.id} value={p.id}>{p.name} ({managementLabel(p.management_type)})</option>
                ))}
              </Select>
            </label>
            <label>
              Wirtschaftsjahr *
              <input type="number" required value={form.plan_year}
                onChange={(e) => setForm({ ...form, plan_year: parseInt(e.target.value, 10) || form.plan_year })} />
            </label>
            <SettlementPeriodSelect key={`${form.property_id}-${form.plan_year}`} propertyId={form.property_id} year={form.plan_year}
              keepFittingDates
              start={form.period_start} end={form.period_end}
              onSelect={period => setForm(current => ({ ...current, plan_year: period.year, period_start: period.period_start, period_end: period.period_end }))} />
            <label>
              Zeitraum von *
              <DateField className={inputClassName} required value={form.period_start} onChange={event => setForm({ ...form, period_start: event.target.value })} />
            </label>
            <label>
              Zeitraum bis *
              <DateField className={inputClassName} required value={form.period_end} onChange={event => setForm({ ...form, period_end: event.target.value })} />
            </label>
            <label>
              Rücklagenzuführung (Jahr)
              <input type="text" inputMode="decimal" placeholder="700,00" value={form.reserve_contribution_total ?? ""}
                onChange={(e) => setForm({ ...form, reserve_contribution_total: e.target.value })} />
            </label>
            <label>
              Fälligkeitstag (monatl.)
              <input type="number" min="1" max="28" value={form.monthly_due_day ?? ""}
                onChange={(e) => setForm({ ...form, monthly_due_day: e.target.value ? Number(e.target.value) : null })} />
            </label>
            <AccountingScopeSelector key={form.property_id} propertyId={form.property_id} value={form.accounting_scope_id} onChange={id => setForm({ ...form, accounting_scope_id: id })} kind="WEG" />
            <ExistingPlanNotice plans={plans} propertyId={form.property_id} scopeId={form.accounting_scope_id}
              start={form.period_start} end={form.period_end} />
            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={saving}>{saving ? "Anlegen…" : "Anlegen"}</button>
              <button type="button" className="btn" onClick={() => setShowForm(false)}>Abbrechen</button>
            </div>
          </form>
        </div>
      )}

      <ListState flush loading={loading} error={loadError} retry={reload} empty={null} />
      {!loading && !loadError && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <ListState flush loading={false} error={null} empty={plans.length === 0 ? "Keine Wirtschaftspläne vorhanden." : null} />
          {plans.length > 0 && <DataTable wide>
            <thead>
              <tr><th>Jahr</th><th>Objekt</th><th>Zeitraum</th><th className="numeric">Rücklage</th><th>Status</th><th></th></tr>
            </thead>
            <tbody>
              {plans.map((p) => (
                <tr key={p.id}>
                  <td>{p.plan_year}</td>
                  <td><BreakableText>{propName(p.property_id)}</BreakableText></td>
                  <td>{formatDate(p.period_start)} bis {formatDate(p.period_end)}</td>
                  <td className="numeric">{formatMoney(centsFromDecimal(p.reserve_contribution_total))}</td>
                  <td><span className={`badge ${STATUS_CSS[p.status] ?? ""}`}>{STATUS_LABELS[p.status] ?? "Unbekannter Status"}</span></td>
                  <td><Link to={`/wirtschaftsplaene/${p.id}`} className="btn btn--small">Details</Link></td>
                </tr>
              ))}
            </tbody>
          </DataTable>}
        </div>
      )}
    </div>
  );
}
