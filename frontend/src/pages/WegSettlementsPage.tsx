import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { managementLabel } from "../lib/domainLabels";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * WEG-Jahresabrechnung list + create (M4). Requires a linked Wirtschaftsplan
 * (Soll source for the Abrechnungsspitze).
 */
import { useEffect, useState, useCallback } from "react";
import { Link, useNavigate } from "react-router-dom";
import { listWegRuns, listProperties, listEconomicPlans, createWegRun } from "../api/endpoints";
import type { WegRun, WegRunCreate, Property, EconomicPlan, LoginResponse } from "../api/types";
import { centsFromDecimal, formatMoney } from "../lib/format";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { wegSettlementContext, wegStatus, canWriteWegStatement, wegReviewError, clearWegSelections } from "../lib/wegSettlementContext";
import { WegSettlementContext } from "../components/WegSettlementContext";
import "./SettlementJourney.css";
import "./WegSettlementJourney.css";
const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };

function emptyForm(): WegRunCreate {
  const y = new Date().getFullYear() - 1;
  return { property_id: "", economic_plan_id: "", period_start: `${y}-01-01`, period_end: `${y}-12-31` };
}

export function WegSettlementsPage() {
  const { session } = useAuth();
  return <WegList key={JSON.stringify([session?.user_id, session?.organization_id, session?.role])} session={session} />;
}

function WegList({ session }: { session: LoginResponse | null }) {
  const canWrite = canWriteWegStatement(session?.role);
  const navigate = useNavigate();
  const [runs, setRuns] = useState<WegRun[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [plans, setPlans] = useState<EconomicPlan[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<WegRunCreate>(emptyForm());
  const [saving, setSaving] = useState(false);

  // The creation form shows what is chosen: the object, and the period once a plan sets it.
  const { property: chosenProperty, period: chosenPeriod } = wegSettlementContext(form, properties);
  const wegProps = properties.filter((p) => p.management_type === "WEG" || p.management_type === "MISCH");
  const plansForProperty = plans.filter((p) => p.property_id === form.property_id);

  const reload = useCallback(() => {
    setLoading(true); setLoadError(null);
    Promise.all([listWegRuns("WEG_JAHRESABRECHNUNG"), listProperties(), listEconomicPlans()])
      .then(([r, pr, pl]) => {
        setRuns(r); setProperties(pr); setPlans(pl);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) clearWegSelections(session);
        setRuns([]); setProperties([]); setPlans([]);
        setLoadError(wegReviewError(err, "WEG-Abrechnungen konnten nicht geladen werden.", "WEG-Abrechnungen konnten nicht geladen werden."));
      })
      .finally(() => setLoading(false));
  }, [session]);

  useEffect(() => reload(), [reload]);

  function planLabel(p: EconomicPlan): string {
    return `Wirtschaftsplan ${p.plan_year} (${p.status === "finalized" ? "finalisiert" : "Entwurf"})`;
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const created = await createWegRun(form);
      setShowForm(false);
      navigate(`/weg-abrechnungen/${created.id}`);
    } catch (err) {
      const message = wegReviewError(err, "WEG-Abrechnung konnte nicht angelegt werden.");
      setError(err instanceof ApiError && [409, 422].includes(err.status)
        ? `${message} Bitte prüfen Sie die Eingaben und versuchen Sie es erneut.` : message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="weg-page grid gap-6 weg-settlement-journey [&>*]:!my-0">
      <div className={headerRow}>
        <h1>WEG-Jahresabrechnungen</h1>
        {canWrite && <button className="btn btn--primary" onClick={() => { setForm(emptyForm()); setShowForm(true); }}>+ Neue WEG-Abrechnung</button>}
      </div>

      {error && <Notice tone="error">{error}</Notice>}

      {showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neue WEG-Jahresabrechnung anlegen</h2>
          {form.property_id && <WegSettlementContext context={{ property: chosenProperty, period: form.economic_plan_id ? chosenPeriod : undefined }} status="Entwurf" />}
          {wegProps.length > 0 && plansForProperty.length === 0 && form.property_id && (
            <p className="empty-hint empty-hint--flush">Für dieses Objekt gibt es noch keinen Wirtschaftsplan. Bitte zuerst einen Wirtschaftsplan anlegen (Soll-Quelle für die Abrechnungsspitze). <Link className="link underline" to="/wirtschaftsplaene">Zu den Wirtschaftsplänen</Link></p>
          )}
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid [&>*]:min-w-0 [&_.ui-select]:w-full">
            <p className="form-full-width">Der Abrechnungskreis wird aus dem gewählten Wirtschaftsplan übernommen.</p>
            <label>
              WEG-Objekt *
              <Select aria-label="WEG-Objekt *" required value={form.property_id} onChange={(e) => setForm({ ...form, property_id: e.target.value, economic_plan_id: "", period_start: "", period_end: "" })}>
                <option value="">Objekt wählen</option>
                {wegProps.map((p) => <option key={p.id} value={p.id}>{p.name} ({managementLabel(p.management_type)})</option>)}
              </Select>
            </label>
            <label>
              Wirtschaftsplan (Soll) *
              <Select aria-label="Wirtschaftsplan (Soll) *" required value={form.economic_plan_id} onChange={(e) => {
                const plan = plansForProperty.find(p => p.id === e.target.value);
                setForm({ ...form, economic_plan_id: e.target.value, period_start: plan?.period_start ?? "", period_end: plan?.period_end ?? "" });
              }}>
                <option value="">Wirtschaftsplan wählen</option>
                {(form.property_id ? plansForProperty : []).map((p) => <option key={p.id} value={p.id}>{planLabel(p)}</option>)}
              </Select>
            </label>
            <label>
              Zeitraum von *
              <DateField required value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} />
            </label>
            <label>
              Zeitraum bis *
              <DateField required value={form.period_end} onChange={(e) => setForm({ ...form, period_end: e.target.value })} />
            </label>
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
          <ListState flush loading={false} error={null} empty={runs.length === 0 ? "Keine WEG-Abrechnungen vorhanden." : null} />
          {runs.length > 0 && <DataTable wide>
            <thead><tr><th>Zeitraum</th><th>Objekt</th><th className="numeric">Σ Abrechnungsspitze</th><th>Status</th><th>Aktion</th></tr></thead>
            <tbody>
              {runs.map((r) => {
                const context = wegSettlementContext(r, properties);
                return (
                <tr key={r.id}>
                  <td data-label="Zeitraum">{context.period}</td>
                  <td data-label="Objekt"><BreakableText>{context.property}</BreakableText></td>
                  <td data-label="Σ Abrechnungsspitze" className="numeric">{r.balance != null ? formatMoney(centsFromDecimal(r.balance)) : "—"}</td>
                  <td data-label="Status"><span className={`badge weg-status ${STATUS_CSS[r.status] ?? ""}`}>{wegStatus(r)}</span></td>
                  <td data-label="Aktion"><Link to={`/weg-abrechnungen/${r.id}`} className="btn btn--small">Details</Link></td>
                </tr>
              ); })}
            </tbody>
          </DataTable>}
        </div>
      )}
    </div>
  );
}
