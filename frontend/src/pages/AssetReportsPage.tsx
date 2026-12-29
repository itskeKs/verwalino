import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { managementLabel } from "../lib/domainLabels";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Vermoegensbericht (§28 IV WEG) list + create (M4).
 */
import { useEffect, useState, useCallback } from "react";
import { formatDate } from "../lib/format";
import { Link, useNavigate } from "react-router-dom";
import { listWegRuns, listProperties, createAssetReport } from "../api/endpoints";
import type { WegRun, AssetReportCreate, Property } from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";

const STATUS_LABELS: Record<string, string> = { draft: "Entwurf", finalized: "Finalisiert" };
const STATUS_CSS: Record<string, string> = { draft: "badge--draft", finalized: "badge--confirmed" };

function emptyForm(): AssetReportCreate {
  const y = new Date().getFullYear() - 1;
  return { property_id: "", period_start: `${y}-01-01`, period_end: `${y}-12-31` };
}

export function AssetReportsPage() {
  const navigate = useNavigate();
  const [runs, setRuns] = useState<WegRun[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [endError, setEndError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<AssetReportCreate>(emptyForm());
  const [saving, setSaving] = useState(false);

  const wegProps = properties.filter((p) => p.management_type === "WEG" || p.management_type === "MISCH");

  const reload = useCallback(() => {
    setLoading(true);
    setLoadError(null);
    Promise.all([listWegRuns("VERMOEGENSBERICHT"), listProperties()])
      .then(([r, pr]) => { setRuns(r); setProperties(pr); })
      .catch((err) => setLoadError(err instanceof ApiError && err.status === 401 ? "Nicht authentifiziert." : errorMessage(err)))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => reload(), [reload]);

  function propName(id: string): string {
    return properties.find((p) => p.id === id)?.name ?? "—";
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setEndError(null);
    try {
      const created = await createAssetReport(form);
      setShowForm(false);
      navigate(`/vermoegensberichte/${created.id}`);
    } catch (err) {
      if (err instanceof ApiError && (err.payload as { field?: string } | undefined)?.field === "period_end") setEndError(err.message);
      else setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Vermögensberichte</h1>
        <button className="btn btn--primary" onClick={() => { setForm(emptyForm()); setEndError(null); setShowForm(true); }}>+ Neuer Vermögensbericht</button>
      </div>

      {error && <Notice tone="error">{error}</Notice>}

      {showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neuen Vermögensbericht anlegen</h2>
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid">
            <label>
              WEG-Objekt *
              <Select required value={form.property_id} onChange={(e) => setForm({ ...form, accounting_scope_id: null, property_id: e.target.value })}>
                <option value="">Objekt wählen</option>
                {wegProps.map((p) => <option key={p.id} value={p.id}>{p.name} ({managementLabel(p.management_type)})</option>)}
              </Select>
            </label>
            <label>Zeitraum von *
              <DateField required value={form.period_start} onChange={(e) => { setEndError(null); setForm({ ...form, period_start: e.target.value }); }} />
            </label>
            <div>
              <label>Stichtag (bis) *
                <DateField required value={form.period_end} aria-invalid={endError !== null}
                  aria-describedby={endError ? "asset-report-end-error" : undefined}
                  onChange={(e) => { setEndError(null); setForm({ ...form, period_end: e.target.value }); }} />
              </label>
              {endError && <p id="asset-report-end-error" role="alert" className="error-text">{endError}</p>}
            </div>
            <AccountingScopeSelector key={form.property_id} propertyId={form.property_id} value={form.accounting_scope_id} onChange={id => setForm({ ...form, accounting_scope_id: id })} kind="WEG" />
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
          <ListState flush loading={false} error={null} empty={runs.length === 0 ? "Keine Vermögensberichte vorhanden." : null} />
          {runs.length > 0 && <DataTable>
            <thead><tr><th>Stichtag</th><th>Objekt</th><th>Status</th><th></th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td data-label="Stichtag">{formatDate(r.period_end)}</td>
                  <td data-label="Objekt"><BreakableText>{propName(r.property_id)}</BreakableText></td>
                  <td data-label="Status"><span className={`badge ${STATUS_CSS[r.status] ?? ""}`}>{STATUS_LABELS[r.status] ?? "Unbekannter Status"}</span></td>
                  <td><Link to={`/vermoegensberichte/${r.id}`} className="btn btn--small">Details</Link></td>
                </tr>
              ))}
            </tbody>
          </DataTable>}
        </div>
      )}
    </div>
  );
}
