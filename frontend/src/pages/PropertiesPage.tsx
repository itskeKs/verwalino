import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { MonthSelect } from "../components/ui/month-select";
import { ListState } from "../components/ui/list-state";
import { areaDecimal, formatDecimal } from "../lib/format";
import { managementLabel, managementLabels } from "../lib/domainLabels";
import { Select } from "../components/ui/select";
/**
 * Properties list -- shows all Objekte (properties) with inline creation.
 */

import { useHistoryPagedList } from "../lib/useHistoryPagedList";
import { useListReturnState } from "../lib/listNavigation";
import { settlementPeriodPattern } from "../lib/settlementPeriod";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { createProperty, updateProperty } from "../api/endpoints";
import type { Property, PropertyCreate, ManagementType } from "../api/types";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { MasterImport } from "../components/MasterImport";
import { useFormOpener } from "../components/openForm";
import { useOrganizationLifecycle } from "../hooks/useOrganizationLifecycle";
import { COOLING_OFF_READ_ONLY_REASON } from "../api/organizationLifecycle";
import { BreakableText } from "../components/ui/BreakableText";

const MANAGEMENT_TYPES = Object.entries(managementLabels).map(([value, label]) => ({ value, label }));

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
  // The rows stay mounted during the refresh after a save, so that the focus can go back to the row's button.
  const page = useHistoryPagedList<Property>("/api/properties/page", { keepOnReload: true });
  const properties = page.items;
  const reload = page.reload;
  const loading = page.loading;
  const [error, setError] = useState<string | null>(null);
  const [zipError, setZipError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const { formRef, press: pressOpener } = useFormOpener(showForm);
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

  function openCreate(button: HTMLElement) {
    if (busyRef.current || pressOpener(button, showForm && !editId)) return;
    setError(null);
    setZipError(null);
    setCreationKey(crypto.randomUUID());
    setWithAudience(false);
    setAudienceReason("");
    setEditId(null);
    setForm(EMPTY_FORM);
    setShowForm(true);
  }

  function openEdit(p: Property, button: HTMLElement) {
    if (busyRef.current || pressOpener(button, showForm && editId === p.id)) return;
    setError(null);
    setZipError(null);
    originalBuilding.current = { construction_year: p.construction_year ?? null, total_area: p.total_area ?? null };
    setEditId(p.id);
    setForm({
      federal_state: p.federal_state ?? null,
      construction_year: p.construction_year ?? null,
      total_area: p.total_area ? formatDecimal(p.total_area).replaceAll(".", "") : null,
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
    const area = form.total_area == null ? null : areaDecimal(form.total_area);
    if (area != null && !/^[0-9]{1,12}(?:\.[0-9]{1,2})?$/.test(area)) {
      setError("Gesamtfläche muss eine nichtnegative Zahl mit höchstens zwölf Vorkomma- und zwei Nachkommastellen sein, zum Beispiel 604,50."); return;
    }
    busyRef.current = true;
    const version = generation.current;
    setSaving(true);
    setError(null);
    setZipError(null);
    try {
      if (editId) {
        const { construction_year, total_area, ...otherFields } = { ...form, total_area: area };
        await updateProperty(editId, {
          ...otherFields,
          ...(construction_year !== originalBuilding.current.construction_year ? { construction_year } : {}),
          ...(total_area !== originalBuilding.current.total_area ? { total_area } : {}),
        });
      } else {
        await createProperty({ ...form, total_area: area, ...(withAudience && session ? { data_audience: {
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
      } else {
        setError(errorMessage(err));
      }
    } finally {
      if (version === generation.current) { busyRef.current = false; setSaving(false); }
    }
  }

  return (
    <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2">
      <div className="property-page-header">
        <div className="grid gap-2 [&>*]:!my-0"><p className="section-label">Ihr Bestand</p><h1>Objekte</h1></div>
        {isWrite && <div className="property-actions">
          <button className="btn" aria-expanded={showMasterImport} aria-controls="master-import-panel" onClick={() => { setMasterImportOpened(true); setShowMasterImport(value => !value); }} {...lock}>
            CSV-Stammdaten importieren
          </button>
          {coolingOff
            ? <button className="btn" {...lock}>Teilungserklärung importieren</button>
            : <Link className="btn" to="/teilungserklaerung/import">
              Teilungserklärung importieren
            </Link>}
          <button className="btn btn--primary" onClick={event => openCreate(event.currentTarget)} {...lock}>
            + Neues Objekt
          </button>
        </div>}
      </div>
      {isWrite && coolingOff && <p id="properties-read-only-reason" className="text-sm text-muted-foreground">{COOLING_OFF_READ_ONLY_REASON}</p>}

      {isWrite && masterImportOpened && <div id="master-import-panel" hidden={!showMasterImport}><MasterImport onImported={reload} /></div>}
      <ListSearch label="Objekte suchen" initialValue={page.query} onSearch={page.setQuery} />

      {isWrite && showForm && (
        <div ref={formRef} className="card grid gap-4 [&>*]:!my-0">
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
              {zipError && <p id="property-zip-code-error" role="alert" className="error-text">{zipError}</p>}
            </div>
            <label>
              Stadt
              <input
                type="text"
                value={form.city ?? ""}
                onChange={(e) => setForm({ ...form, city: e.target.value })}
              />
            </label>
            <div className="grid min-w-0 gap-2 [&>*]:!my-0">
              <label className="min-w-0">
                Bundesland
                <Select className="w-full min-w-0" aria-label="Bundesland" value={form.federal_state ?? ""}
                  onChange={event => setForm({ ...form, federal_state: event.target.value || null })}>
                  <option value="">Nicht festgelegt – bundesweite Feiertage</option>
                  {FEDERAL_STATES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </Select>
              </label>
              <p className="text-sm text-muted-foreground">Für die Mietfälligkeit gelten die landesweiten Feiertage. Örtliche Feiertage werden nicht berücksichtigt.</p>
            </div>
            <div className="grid gap-2">
              <MonthSelect label="Beginn des Abrechnungszeitraums" value={form.fiscal_year_start_month ?? 1}
                onChange={event => setForm({ ...form, fiscal_year_start_month: Number(event.target.value) })} />
              <p className="text-sm text-muted-foreground">{settlementPeriodPattern(form.fiscal_year_start_month ?? 1)}</p>
            </div>
            <label>Baujahr
              <input type="number" min="1" max="9999" step="1" value={form.construction_year ?? ""} onChange={event => setForm({ ...form, construction_year: event.target.value === "" ? null : Number(event.target.value) })} />
            </label>
            <label>Gesamtfläche (m²)
              <input type="text" inputMode="decimal" value={form.total_area ?? ""} onChange={event => setForm({ ...form, total_area: event.target.value || null })} />
            </label>
            {!editId && session?.role === "OWNER_ADMIN" && <fieldset style={{ gridColumn: "1 / -1", minWidth: 0, display: "grid", gap: "16px" }}>
              <legend>Datenfreigabe für das neue Objekt</legend>
              <label className="choice-hang">
                <input type="checkbox" checked={withAudience} onChange={event => setWithAudience(event.target.checked)} />
                <span>Datenbereich anlegen und mir Lesen, Bearbeiten, Freigeben und Exportieren erlauben</span>
              </label>
              {withAudience && <label>Begründung der Freigabe *
                <input required maxLength={2000} value={audienceReason} onChange={event => setAudienceReason(event.target.value)} />
              </label>}
              <p className="muted">Weitere Teamfreigaben können anschließend unter Gebäudedaten-Rechte eingerichtet werden.</p>
            </fieldset>}
            {error && <div className="form-full-width"><Notice tone="error" inView>{error}</Notice></div>}
            <div className="actions form-full-width">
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

      <ListState flush loading={loading && !properties.length} error={page.error} retry={reload}
        empty={properties.length ? null : page.query ? "Keine Objekte für diese Suche gefunden." : "Keine Objekte vorhanden."} />
      {properties.length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <DataTable wide>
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
                      <BreakableText>{p.name}</BreakableText>
                    </Link>
                  </td>
                  <td>
                    <span className={`badge badge--${p.management_type.toLowerCase()}`}>
                      {managementLabel(p.management_type)}
                    </span>
                  </td>
                  <td><BreakableText>{[p.street, [p.zip_code, p.city].filter(Boolean).join(" ")].filter(Boolean).join(", ") || "—"}</BreakableText></td>
                  <td>{settlementPeriodPattern(p.fiscal_year_start_month)}</td>
                  <td>{isWrite && <button className="btn btn--small" onClick={event => openEdit(p, event.currentTarget)} {...lock}>Bearbeiten</button>}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      )}
      <MoreResults available={!!page.nextCursor} loading={loading} onMore={() => void page.loadMore()} />
    </div>
  );
}
