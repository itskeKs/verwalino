/**
 * WEG-Jahresabrechnung list + create (M4). Requires a linked Wirtschaftsplan
 * (Soll source for the Abrechnungsspitze).
 */
import { useEffect, useState, useCallback } from "react";
import { Link, useNavigate } from "react-router-dom";
import { listWegRuns, listProperties, listEconomicPlans, listOwnerProfiles, listPersons, createWegRun } from "../api/endpoints";
import type { WegRun, WegRunCreate, Property, EconomicPlan, LoginResponse, OwnerProfile, Person } from "../api/types";
import { centsFromDecimal, formatMoney } from "../lib/format";

import { useAuth } from "../auth/useAuth";
import { wegSettlementContext, wegStatus, savedWegSelection, wegReviewStorageKey, wegAccessDenied, wegReviewError, clearWegSelections } from "../lib/wegSettlementContext";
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
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const navigate = useNavigate();
  const [runs, setRuns] = useState<WegRun[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [plans, setPlans] = useState<EconomicPlan[]>([]);
  const [owners, setOwners] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<WegRunCreate>(emptyForm());
  const [saving, setSaving] = useState(false);

  const wegProps = properties.filter((p) => p.management_type === "WEG" || p.management_type === "MISCH");
  const plansForProperty = plans.filter((p) => p.property_id === form.property_id);

  const reload = useCallback(() => {
    setLoading(true); setLoadError(null);
    Promise.all([listWegRuns("WEG_JAHRESABRECHNUNG"), listProperties(), listEconomicPlans()])
      .then(async ([r, pr, pl]) => {
        if (r.some(run => savedWegSelection(run, wegReviewStorageKey(run.id, session)))) {
          const [op, pe] = await Promise.all([listOwnerProfiles(), listPersons()]);
          setOwners(op); setPersons(pe);
        }
        setRuns(r); setProperties(pr); setPlans(pl);
      })
      .catch((err) => {
        if (wegAccessDenied(err)) { clearWegSelections(session); setRuns([]); setOwners([]); setPersons([]); setProperties([]); setPlans([]); }
        setLoadError(wegReviewError(err, "WEG-Abrechnungen konnten nicht geladen werden."));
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
      setError(wegReviewError(err, "WEG-Abrechnung konnte nicht angelegt werden."));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="today settlement-journey weg-settlement-journey">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1rem", flexWrap: "wrap", gap: "0.5rem" }}>
        <h1 style={{ margin: 0 }}>WEG-Jahresabrechnungen</h1>
        {canWrite && <button className="btn btn--primary" onClick={() => { setForm(emptyForm()); setShowForm(true); }}>+ Neue WEG-Abrechnung</button>}
      </div>

      {error && <p role="alert" className="error-text">{error} Bitte prüfen Sie die Eingaben und versuchen Sie es erneut.</p>}

      {showForm && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2>Neue WEG-Jahresabrechnung anlegen</h2>
          <WegSettlementContext context={wegSettlementContext(form, properties)} status="Entwurf" />
          {wegProps.length > 0 && plansForProperty.length === 0 && form.property_id && (
            <p className="empty-hint">Für dieses Objekt gibt es noch keinen Wirtschaftsplan. Bitte zuerst einen Wirtschaftsplan anlegen (Soll-Quelle für die Abrechnungsspitze). <Link className="link" to="/wirtschaftsplaene">Zu den Wirtschaftsplänen</Link></p>
          )}
          <form onSubmit={handleSubmit} className="form-grid [&>*]:min-w-0 [&_select]:w-full">
            <p>Der Abrechnungskreis wird aus dem gewählten Wirtschaftsplan übernommen.</p>
            <label>
              WEG-Objekt *
              <select aria-label="WEG-Objekt *" required value={form.property_id} onChange={(e) => setForm({ ...form, property_id: e.target.value, economic_plan_id: "", period_start: "", period_end: "" })}>
                <option value="">-- Objekt wählen --</option>
                {wegProps.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.management_type})</option>)}
              </select>
            </label>
            <label>
              Wirtschaftsplan (Soll) *
              <select aria-label="Wirtschaftsplan (Soll) *" required value={form.economic_plan_id} onChange={(e) => {
                const plan = plansForProperty.find(p => p.id === e.target.value);
                setForm({ ...form, economic_plan_id: e.target.value, period_start: plan?.period_start ?? "", period_end: plan?.period_end ?? "" });
              }}>
                <option value="">-- Wirtschaftsplan wählen --</option>
                {(form.property_id ? plansForProperty : []).map((p) => <option key={p.id} value={p.id}>{planLabel(p)}</option>)}
              </select>
            </label>
            <label>
              Zeitraum von *
              <input type="date" required value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} />
            </label>
            <label>
              Zeitraum bis *
              <input type="date" required value={form.period_end} onChange={(e) => setForm({ ...form, period_end: e.target.value })} />
            </label>
            <div className="form-actions">
              <button type="submit" className="btn btn--primary" disabled={saving}>{saving ? "Anlegen…" : "Anlegen"}</button>
              <button type="button" className="btn" onClick={() => setShowForm(false)}>Abbrechen</button>
            </div>
          </form>
        </div>
      )}

      {loadError ? <><p role="alert" className="error-text">{loadError}</p><button className="btn" onClick={reload}>Erneut laden</button></> : loading ? (
        <p>Lade…</p>
      ) : runs.length === 0 ? (
        <p className="empty-hint">Keine WEG-Abrechnungen vorhanden.</p>
      ) : (
        <div className="card overflow-x-auto">
          <table className="data-table">
            <thead><tr><th>Zeitraum</th><th>Objekt</th><th>Einheit</th><th>Eigentümer</th><th style={{ textAlign: "right" }}>Σ Abrechnungsspitze</th><th>Status</th><th>Aktion</th></tr></thead>
            <tbody>
              {runs.map((r) => {
                const context = wegSettlementContext(r, properties, savedWegSelection(r, wegReviewStorageKey(r.id, session)), owners, persons);
                return (
                <tr key={r.id}>
                  <td data-label="Zeitraum">{context.period}</td>
                  <td data-label="Objekt">{context.property}</td>
                  <td data-label="Einheit">{context.unit}</td>
                  <td data-label="Eigentümer">{context.owner}</td>
                  <td data-label="Σ Abrechnungsspitze" className="weg-money" style={{ fontFamily: "var(--mono)", textAlign: "right" }}>{r.balance != null ? formatMoney(centsFromDecimal(r.balance)) : "—"}</td>
                  <td data-label="Status"><span className={`badge ${STATUS_CSS[r.status] ?? ""}`}>{wegStatus(r)}</span></td>
                  <td data-label="Aktion"><Link to={`/weg-abrechnungen/${r.id}`} className="btn btn--small">Details</Link></td>
                </tr>
              ); })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
