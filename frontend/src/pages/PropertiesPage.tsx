import { Select } from "../components/ui/select";
/**
 * Properties list -- shows all Objekte (properties) with inline creation.
 */

import { useHistoryPagedList } from "../lib/useHistoryPagedList";
import { useListReturnState } from "../lib/listNavigation";
import { settlementPeriodPattern } from "../lib/settlementPeriod";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Building2, ArrowRight } from "lucide-react";
import { createProperty, updateProperty } from "../api/endpoints";
import type { Property, PropertyCreate, ManagementType } from "../api/types";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { MasterImport } from "../components/MasterImport";
import { useOrganizationLifecycle } from "../hooks/useOrganizationLifecycle";
import { COOLING_OFF_READ_ONLY_REASON } from "../api/organizationLifecycle";

const MANAGEMENT_TYPES: { value: ManagementType; label: string }[] = [
  { value: "MIET", label: "Mietobjekt" },
  { value: "WEG", label: "WEG" },
  { value: "SEV", label: "SEV" },
  { value: "MISCH", label: "Mischobjekt" },
];

const FEDERAL_STATES = [
  ["BW", "Baden-Württemberg"], ["BY", "Bayern"], ["BE", "Berlin"],
  ["BB", "Brandenburg"], ["HB", "Bremen"], ["HH", "Hamburg"],
  ["HE", "Hessen"], ["MV", "Mecklenburg-Vorpommern"], ["NI", "Niedersachsen"],
  ["NW", "Nordrhein-Westfalen"], ["RP", "Rheinland-Pfalz"], ["SL", "Saarland"],
  ["SN", "Sachsen"], ["ST", "Sachsen-Anhalt"], ["SH", "Schleswig-Holstein"], ["TH", "Thüringen"],
];

const EMPTY_FORM: PropertyCreate = {
  federal_state: null,
  construction_year: null,
  total_area: null,
  name: "",
  street: "",
  zip_code: "",
  city: "",
  management_type: "MIET",
  fiscal_year_start_month: 1,
};

export function PropertiesPage() {
  const listReturnState = useListReturnState();
  const { session } = useAuth();
  const isWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  // During the cooling-off period of a pending deletion the API refuses every write: say so up front instead of on save.
  const { coolingOff } = useOrganizationLifecycle();
  const lock = coolingOff ? { disabled: true, "aria-describedby": "properties-read-only-reason" } : {};
  const page = useHistoryPagedList<Property>("/api/properties/page");
  const properties = page.items;
  const reload = page.reload;
  const loading = page.loading;
  const [error, setError] = useState<string | null>(null);
  const [zipError, setZipError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [showMasterImport, setShowMasterImport] = useState(false);
  const [masterImportOpened, setMasterImportOpened] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [form, setForm] = useState<PropertyCreate>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [creationKey, setCreationKey] = useState(() => crypto.randomUUID());
  const [withAudience, setWithAudience] = useState(false);
  const [audienceReason, setAudienceReason] = useState("");
  const busyRef = useRef(false);
  const generation = useRef(0);
  const originalBuilding = useRef<Pick<Property, "construction_year" | "total_area">>({});
  const invalidateGeneration = useCallback(() => { generation.current++; }, []);
  useEffect(() => { invalidateGeneration(); return invalidateGeneration; }, [invalidateGeneration]);

  function openCreate() {
    if (busyRef.current) return;
    setError(null);
    setZipError(null);
    setCreationKey(crypto.randomUUID());
    setWithAudience(false);
    setAudienceReason("");
    setEditId(null);
    setForm(EMPTY_FORM);
    setShowForm(true);
  }

  function openEdit(p: Property) {
    if (busyRef.current) return;
    setError(null);
    setZipError(null);
    originalBuilding.current = { construction_year: p.construction_year ?? null, total_area: p.total_area ?? null };
    setEditId(p.id);
    setForm({
      federal_state: p.federal_state ?? null,
      construction_year: p.construction_year ?? null,
      total_area: p.total_area ?? null,
      name: p.name,
      street: p.street,
      zip_code: p.zip_code,
      city: p.city,
      management_type: p.management_type,
      fiscal_year_start_month: p.fiscal_year_start_month,
    });
    setShowForm(true);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!isWrite || busyRef.current) return;
    if (form.construction_year != null && (!Number.isInteger(form.construction_year) || form.construction_year < 1 || form.construction_year > 9999)) {
      setError("Baujahr muss eine ganze Zahl zwischen 1 und 9999 sein."); return;
    }
    if (form.total_area != null && !/^[0-9]{1,12}(?:\.[0-9]{1,2})?$/.test(form.total_area)) {
      setError("Gesamtfläche muss eine nichtnegative Dezimalzahl bis 999999999999.99 mit höchstens zwei Nachkommastellen sein (Dezimalpunkt)."); return;
    }
    busyRef.current = true;
    const version = generation.current;
    setSaving(true);
    setError(null);
    setZipError(null);
    try {
      if (editId) {
        const { construction_year, total_area, ...otherFields } = form;
        await updateProperty(editId, {
          ...otherFields,
          ...(construction_year !== originalBuilding.current.construction_year ? { construction_year } : {}),
          ...(total_area !== originalBuilding.current.total_area ? { total_area } : {}),
        });
      } else {
        await createProperty({ ...form, ...(withAudience && session ? { data_audience: {
          label: form.name.trim(), reason: audienceReason.trim(), grants: [{
            user_id: session.user_id, capabilities: ["read", "prepare", "approve", "export"], reason: audienceReason.trim(),
          }],
        } } : {}) }, creationKey);
      }
      if (version !== generation.current) return;
      setShowForm(false);
      setEditId(null);
      reload();
    } catch (err) {
      if (version !== generation.current) return;
      if (err instanceof ApiError && (err.payload as { field?: string } | undefined)?.field === "zip_code") {
        setZipError(err.message);
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      if (version === generation.current) { busyRef.current = false; setSaving(false); }
    }
  }

  return (
    <div className="paged-list">
      <div className="property-page-header">
        <div><p className="section-label">Ihr Bestand</p><h1>Objekte</h1></div>
        {isWrite && <div className="property-actions">
          <button className="btn" aria-expanded={showMasterImport} aria-controls="master-import-panel" onClick={() => { setMasterImportOpened(true); setShowMasterImport(value => !value); }} {...lock}>
            CSV-Stammdaten importieren
          </button>
          {coolingOff
            ? <button className="btn" {...lock}>Teilungserklärung importieren</button>
            : <Link className="btn" to="/teilungserklaerung/import">
              Teilungserklärung importieren
            </Link>}
          <button className="btn btn--primary" onClick={openCreate} {...lock}>
            + Neues Objekt
          </button>
        </div>}
      </div>
      {isWrite && coolingOff && <p id="properties-read-only-reason" className="mb-3 text-sm text-muted-foreground">{COOLING_OFF_READ_ONLY_REASON}</p>}

      {isWrite && masterImportOpened && <div id="master-import-panel" hidden={!showMasterImport}><MasterImport onImported={reload} /></div>}
      <ListSearch label="Objekte suchen" initialValue={page.query} onSearch={page.setQuery} />
      {(error || page.error) && <p className="error-text">{error || page.error}</p>}

      {isWrite && showForm && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2>{editId ? "Objekt bearbeiten" : "Neues Objekt anlegen"}</h2>
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid">
            <fieldset disabled={saving} style={{ border: 0, padding: 0, minWidth: 0, display: "contents" }}>
            <label>
              Name *
              <input
                type="text"
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </label>
            <label>
              Verwaltungsart *
              <Select
                aria-label="Verwaltungsart *"
                value={form.management_type}
                onChange={(e) => setForm({ ...form, management_type: e.target.value as ManagementType })}
              >
                {MANAGEMENT_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>{t.label}</option>
                ))}
              </Select>
            </label>
            <label>
              Straße
              <input
                type="text"
                value={form.street ?? ""}
                onChange={(e) => setForm({ ...form, street: e.target.value })}
              />
            </label>
            <div>
              <label>
                PLZ
                <input
                  type="text"
                  aria-invalid={zipError !== null}
                  aria-describedby={zipError ? "property-zip-code-error" : undefined}
                  value={form.zip_code ?? ""}
                  onChange={(e) => {
                    setZipError(null);
                    setForm({ ...form, zip_code: e.target.value });
                  }}
                />
              </label>
              {zipError && <p id="property-zip-code-error" role="alert" className="error-text mt-1">{zipError}</p>}
            </div>
            <label>
              Stadt
              <input
                type="text"
                value={form.city ?? ""}
                onChange={(e) => setForm({ ...form, city: e.target.value })}
              />
            </label>
            <label className="min-w-0">
              Bundesland
              <Select className="w-full min-w-0" aria-label="Bundesland" value={form.federal_state ?? ""}
                onChange={event => setForm({ ...form, federal_state: event.target.value || null })}>
                <option value="">Nicht festgelegt – bundesweite Feiertage</option>
                {FEDERAL_STATES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </Select>
            </label>
            <p className="text-sm text-muted-foreground">Für die Mietfälligkeit gelten die landesweiten Feiertage. Örtliche Feiertage werden nicht berücksichtigt.</p>
            <label>
              Beginn des Abrechnungszeitraums
              <Select
                aria-label="Beginn des Abrechnungszeitraums"
                value={form.fiscal_year_start_month ?? 1}
                onChange={(e) => setForm({ ...form, fiscal_year_start_month: Number(e.target.value) })}
              >
                {Array.from({ length: 12 }, (_, i) => (
                  <option key={i + 1} value={i + 1}>{i + 1}</option>
                ))}
              </Select>
            </label>
            <p className="text-sm text-muted-foreground">{settlementPeriodPattern(form.fiscal_year_start_month ?? 1)}</p>
            <label>Baujahr
              <input type="number" min="1" max="9999" step="1" value={form.construction_year ?? ""} onChange={event => setForm({ ...form, construction_year: event.target.value === "" ? null : Number(event.target.value) })} />
            </label>
            <label>Gesamtfläche (m²)
              <input type="text" inputMode="decimal" value={form.total_area ?? ""} onChange={event => setForm({ ...form, total_area: event.target.value || null })} />
            </label>
            {!editId && session?.role === "OWNER_ADMIN" && <fieldset style={{ gridColumn: "1 / -1", minWidth: 0, display: "grid", gap: "0.65rem" }}>
              <legend>Datenfreigabe für das neue Objekt</legend>
              <label style={{ display: "flex", flexDirection: "row", alignItems: "flex-start", gap: "0.5rem" }}>
                <input type="checkbox" style={{ marginTop: "0.2rem", flexShrink: 0 }} checked={withAudience} onChange={event => setWithAudience(event.target.checked)} />
                <span>Datenbereich anlegen und mir Lesen, Bearbeiten, Freigeben und Exportieren erlauben</span>
              </label>
              {withAudience && <label>Begründung der Freigabe
                <input required maxLength={2000} value={audienceReason} onChange={event => setAudienceReason(event.target.value)} />
              </label>}
              <p className="muted">Weitere Teamfreigaben können anschließend unter Gebäudedaten-Rechte eingerichtet werden.</p>
            </fieldset>}
            <div className="form-actions">
              <button type="submit" className="btn btn--primary" disabled={saving}>
                {saving ? "Speichern…" : "Speichern"}
              </button>
              <button type="button" className="btn" onClick={() => setShowForm(false)}>
                Abbrechen
              </button>
            </div>
            </fieldset>
          </form>
        </div>
      )}

      {loading && properties.length === 0 ? (
        <p>Lade…</p>
      ) : properties.length === 0 ? (
        <p className="empty-hint">{page.query ? "Keine Objekte für diese Suche gefunden." : "Keine Objekte vorhanden."}</p>
      ) : (
        <><div className="card paged-table property-table">
          <table className="data-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Typ</th>
                <th>Adresse</th>
                <th>Abrechnungszeitraum</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {properties.map((p) => (
                <tr key={p.id}>
                  <td>
                    <Link to={`/objekte/${p.id}`} state={listReturnState} className="link">
                      {p.name}
                    </Link>
                  </td>
                  <td>
                    <span className={`badge badge--${p.management_type.toLowerCase()}`}>
                      {p.management_type}
                    </span>
                  </td>
                  <td>{[p.street, p.zip_code, p.city].filter(Boolean).join(", ") || "—"}</td>
                  <td>{settlementPeriodPattern(p.fiscal_year_start_month)}</td>
                  <td>{isWrite && <button className="btn btn--small" onClick={() => openEdit(p)} {...lock}>Bearbeiten</button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="property-cards">
          {properties.map(property => <article className="property-card" key={property.id}>
            <div className="property-card-heading"><Building2 aria-hidden="true" /><span className={`badge badge--${property.management_type.toLowerCase()}`}>{MANAGEMENT_TYPES.find(type => type.value === property.management_type)?.label ?? property.management_type}</span></div>
            <h2><Link className="link" to={`/objekte/${property.id}`} state={listReturnState}>{property.name}</Link></h2>
            <p className="property-card-address">{[property.street, property.zip_code, property.city].filter(Boolean).join(", ") || "Keine Adresse hinterlegt"}</p>
            <dl><dt>Abrechnungszeitraum</dt><dd>{settlementPeriodPattern(property.fiscal_year_start_month)}</dd></dl>
            <div className="property-card-actions"><Link className="btn" to={`/objekte/${property.id}`} state={listReturnState}>Objekt öffnen<ArrowRight size={15} aria-hidden="true" /></Link>{isWrite && <button className="btn" onClick={() => openEdit(property)} {...lock}>Bearbeiten</button>}</div>
          </article>)}
        </div></>
      )}
      <MoreResults available={!!page.nextCursor} loading={loading} onMore={() => void page.loadMore()} />
    </div>
  );
}
