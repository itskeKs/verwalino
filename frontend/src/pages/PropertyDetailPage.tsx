import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { managementLabel, usageLabel, usageLabels } from "../lib/domainLabels";
import { areaDecimal, formatDecimal } from "../lib/format";
import { DataTable } from "../components/ui/table";
import { Select } from "../components/ui/select";
/**
 * Property detail page -- shows property info and its units.
 * Units can be created/edited inline.
 */

import { useForwardListReturnState } from "../lib/listNavigation";
import { ListBackLink } from "../components/ListBackLink";
import { settlementPeriodPattern } from "../lib/settlementPeriod";
import { formatLegalMea } from "../lib/mea";
import { useEffect, useState, useCallback, useRef } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import { getProperty, getPropertyKnowledge, listUnits, createUnit, updateUnit, confirmMeaScale, deleteProperty } from "../api/endpoints";
import type { Property, PropertyKnowledgeOverview, Unit, UnitCreate, UnitUpdate, UsageType } from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { AttachmentsPanel } from "../components/AttachmentsPanel";
import { MeterPanel } from "../components/MeterPanel";
import { WegDunningFees } from "../components/WegDunningFees";
import { assignsOwners, ownershipEntryPath } from "../lib/ownershipEntry";

import { MasterDataDelete } from "../components/MasterDataDelete";
import { useFormOpener } from "../components/openForm";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

const USAGE_TYPES = Object.entries(usageLabels).map(([value, label]) => ({ value, label }));

interface UnitFormData {
  number: string;
  location: string;
  area: string;
  heated_area: string;
  usage_type: UsageType;
  mea: string;
  building_part: string;
}

const EMPTY_UNIT_FORM: UnitFormData = {
  number: "",
  location: "",
  area: "",
  heated_area: "",
  usage_type: "WOHNUNG",
  mea: "",
  building_part: "",
};

/** The API returns a unit's MEA with six decimals ("250.000000"); the form takes a whole number, so the pre-fill drops them. */
function meaPrefill(mea: string | null): string {
  return (mea ?? "").replace(/\.0+$/, "");
}

export function PropertyDetailPage() {
  const { propertyId } = useParams<{ propertyId: string }>();
  return <PropertyDetailPageContent key={propertyId} propertyId={propertyId} />;
}

function PropertyDetailPageContent({ propertyId }: { propertyId?: string }) {
  const listReturnState = useForwardListReturnState("/objekte");
  const navigate = useNavigate();

  const { session } = useAuth();
  const isWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const requestVersion = useRef(0);
  const unitsHeading = useRef<HTMLHeadingElement>(null);
  const [property, setProperty] = useState<Property | null>(null);
  const [units, setUnits] = useState<Unit[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showUnitForm, setShowUnitForm] = useState(false);
  const [editingUnit, setEditingUnit] = useState<Unit | null>(null);
  const [unitForm, setUnitForm] = useState<UnitFormData>(EMPTY_UNIT_FORM);
  const [unitNumberError, setUnitNumberError] = useState<string | null>(null);
  const [unitAreaError, setUnitAreaError] = useState<{ field: "area" | "heated_area"; message: string } | null>(null);
  const [unitMeaError, setUnitMeaError] = useState<string | null>(null);
  const [unitFormError, setUnitFormError] = useState<string | null>(null);
  const [meaScaleError, setMeaScaleError] = useState<string | null>(null);
  const { formRef: unitFormRef, press: pressUnit } = useFormOpener(showUnitForm);
  const [saving, setSaving] = useState(false);
  // Where the saved form stood: the confirmation is shown there, in the units section or where the MEA card was.
  const [success, setSuccess] = useState<{ at: "mea" | "unit"; text: string } | null>(null);
  const [knowledge, setKnowledge] = useState<PropertyKnowledgeOverview | null>(null);
  const [meaDenominator, setMeaDenominator] = useState<string>("");
  const [confirmingMea, setConfirmingMea] = useState(false);

  const reload = useCallback(() => {
    if (!propertyId) return;
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    Promise.all([
      getProperty(propertyId),
      listUnits(propertyId),
      getPropertyKnowledge(propertyId).catch(() => null),
    ])
      .then(([p, u, overview]) => {
        if (version !== requestVersion.current) return;
        setProperty(p);
        setUnits(u);
        setKnowledge(overview);
      })
      .catch((err) => {
        if (version !== requestVersion.current) return;
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) setProperty(null);
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else if (err instanceof ApiError && err.status === 404) {
          setError("Objekt nicht gefunden.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (version === requestVersion.current) setLoading(false); });
  }, [propertyId]);

  const invalidateRequests = useCallback(() => { requestVersion.current++; }, []);
  useEffect(() => { reload(); return invalidateRequests; }, [reload, invalidateRequests]);

  async function handleConfirmMeaScale(e: React.FormEvent) {
    e.preventDefault();
    if (!propertyId || !property) return;
    setSuccess(null);
    setConfirmingMea(true);
    setError(null);
    setMeaScaleError(null);
    try {
      const denominator = Number(meaDenominator);
      if (!Number.isSafeInteger(denominator) || denominator < 1) {
        setMeaScaleError("Nenner muss eine positive ganze Zahl sein.");
        return;
      }
      await confirmMeaScale(propertyId, denominator);
      setSuccess({ at: "mea", text: "MEA-Skala gespeichert." });
      setMeaDenominator("");
      reload();
    } catch (err) {
      setMeaScaleError(errorMessage(err));
    } finally {
      setConfirmingMea(false);
    }
  }

  function openCreateUnit(button: HTMLElement) {
    if (pressUnit(button, showUnitForm && !editingUnit)) return;
    setUnitNumberError(null);
    setUnitAreaError(null);
    setUnitMeaError(null);
    setUnitFormError(null);
    setEditingUnit(null);
    setUnitForm(EMPTY_UNIT_FORM);
    setShowUnitForm(true);
  }

  function openEditUnit(u: Unit, button: HTMLElement) {
    if (pressUnit(button, showUnitForm && editingUnit?.id === u.id)) return;
    setUnitNumberError(null);
    setUnitAreaError(null);
    setUnitMeaError(null);
    setUnitFormError(null);
    setEditingUnit(u);
    setUnitForm({
      number: u.number,
      location: u.location,
      area: u.area ? formatDecimal(u.area).replaceAll(".", "") : "",
      heated_area: u.heated_area ? formatDecimal(u.heated_area).replaceAll(".", "") : "",
      usage_type: u.usage_type,
      mea: meaPrefill(u.mea),
      building_part: u.building_part ?? "",
    });
    setShowUnitForm(true);
  }

  async function handleUnitSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!propertyId) return;
    setSuccess(null);
    setSaving(true);
    setError(null);
    setUnitNumberError(null);
    setUnitAreaError(null);
    setUnitMeaError(null);
    setUnitFormError(null);
    try {
      if (editingUnit) {
        const body: UnitUpdate = {
          number: unitForm.number,
          location: unitForm.location,
          usage_type: unitForm.usage_type,
        };
        if (unitForm.area && areaDecimal(unitForm.area) !== editingUnit.area) body.area = areaDecimal(unitForm.area);
        if (unitForm.heated_area && areaDecimal(unitForm.heated_area) !== editingUnit.heated_area) body.heated_area = areaDecimal(unitForm.heated_area);
        if (unitForm.mea) body.mea = unitForm.mea;
        body.building_part = unitForm.building_part;
        await updateUnit(editingUnit.id, body);
      } else {
        const body: UnitCreate = {
          property_id: propertyId,
          number: unitForm.number,
          location: unitForm.location,
          usage_type: unitForm.usage_type,
        };
        if (unitForm.area) body.area = areaDecimal(unitForm.area);
        if (unitForm.heated_area) body.heated_area = areaDecimal(unitForm.heated_area);
        if (unitForm.mea) body.mea = unitForm.mea;
        if (unitForm.building_part) body.building_part = unitForm.building_part;
        await createUnit(body);
      }
      setSuccess({ at: "unit", text: "Einheit gespeichert." });
      setShowUnitForm(false);
      setEditingUnit(null);
      reload();
    } catch (err) {
      if (err instanceof ApiError && (
        (err.status === 422 && err.code === "unit_number_too_long") ||
        (err.status === 409 && err.code === "duplicate_unit_number")
      )) {
        setUnitNumberError(err.message);
      } else if (err instanceof ApiError && err.status === 422 && (
        err.code === "invalid_unit_area" || err.code === "invalid_unit_heated_area"
      )) {
        setUnitAreaError({ field: err.code === "invalid_unit_area" ? "area" : "heated_area", message: err.message });
      } else if (err instanceof ApiError && err.status === 422 && (err.code === "unit_mea_thousands_dot" || err.code === "MEA_MUST_BE_INTEGER")) {
        setUnitMeaError(err.message);
      } else {
        setUnitFormError(errorMessage(err));
      }
    } finally {
      setSaving(false);
    }
  }

  const jumpToUnits = (event: React.MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    unitsHeading.current?.scrollIntoView?.({ block: "start" });
    unitsHeading.current?.focus({ preventScroll: true });
  };

  if (loading && !property) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!property) return (
    <div className="grid gap-6">
      <p><ListBackLink to="/objekte" className="link">&larr; Alle Objekte</ListBackLink></p>
      <h1>Objekt</h1>
      <ListState flush loading={false} error={error ?? "Objekt nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const showMea = property.management_type !== "MIET" || units.some(unit => unit.mea !== null);
  const confirmation = (at: "mea" | "unit") => success?.at === at
    && <Notice tone="success" confirmation onClose={() => setSuccess(null)}>{success.text}</Notice>;
  const documentCount = knowledge?.documents.length ?? 0;
  const ruleCount = Object.values(knowledge?.rules_by_topic ?? {}).flat().length;

  return (
    <div className="grid gap-6 [&>*]:!my-0" style={{ overflowAnchor: "none" }}>
      <p>
        <ListBackLink to="/objekte" className="link">&larr; Alle Objekte</ListBackLink>
      </p>
      <div className={headerRow}>
        <h1><BreakableText>{property.name}</BreakableText></h1>
        <div className="actions">
          <a className="btn" href="#einheiten" onClick={jumpToUnits}>Zu den Einheiten</a>
          {isWrite && <Link className="btn btn--primary" to={`/aufgaben?${new URLSearchParams({ property_id: property.id, create: "1" })}`}>Aufgabe anlegen</Link>}
          {isWrite && <MasterDataDelete entityId={property.id} title="Objekt löschen" entityName={property.name} remove={deleteProperty} onDeleted={() => navigate("/objekte", { replace: true })} />}
        </div>
      </div>

      {error && <Notice tone="error">{error}</Notice>}

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Objektdaten</h2>
        <DataTable>
          <tbody>
            <tr><th scope="row">Verwaltungsart</th><td><span className={`badge badge--${property.management_type.toLowerCase()}`}>{managementLabel(property.management_type)}</span></td></tr>
            <tr><th scope="row">Straße</th><td><BreakableText>{property.street || "—"}</BreakableText></td></tr>
            <tr><th scope="row">PLZ / Stadt</th><td><BreakableText>{[property.zip_code, property.city].filter(Boolean).join(" ") || "—"}</BreakableText></td></tr>
            <tr><th scope="row">Baujahr</th><td>{property.construction_year ?? "—"}</td></tr>
            <tr><th scope="row">Gesamtfläche</th><td>{property.total_area ? `${formatDecimal(property.total_area)}\u00a0m²` : "—"}</td></tr>
            <tr><th scope="row">Beginn des Abrechnungszeitraums</th><td>{settlementPeriodPattern(property.fiscal_year_start_month)}</td></tr>
          </tbody>
        </DataTable>
      </div>

      {(property.management_type === "WEG" || property.management_type === "MISCH") && (
        <WegDunningFees propertyId={property.id} canEdit={session?.role === "OWNER_ADMIN"} />
      )}

      {confirmation("mea")}
      {isWrite && showMea && property.mea_scale_status === "LEGACY_UNCONFIRMED" && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>MEA-Skala bestätigen</h2>
          <p>
            Bisheriger Status: <span className="badge badge--warning">Skala noch nicht bestätigt</span>.
            Bitte geben Sie den Nenner der MEA-Skala ein (z. B. 1000 für 1000 Gesamteinheiten).
          </p>
          {meaScaleError && <Notice tone="error" inView>{meaScaleError}</Notice>}
          <form onSubmit={handleConfirmMeaScale} className="form-grid">
            <label>
              Nenner *
              <input
                type="number"
                required
                min="1"
                value={meaDenominator}
                onChange={(e) => setMeaDenominator(e.target.value)}
                placeholder="z. B. 1000"
              />
            </label>
            <div className="actions"><button
              type="submit" 
              className="btn btn--primary"
              disabled={confirmingMea}
            >
              {confirmingMea ? "Bestätige…" : "MEA-Skala bestätigen"}
            </button></div>
          </form>
        </div>
      )}

      <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="property-knowledge-heading">
        <h2 id="property-knowledge-heading">Dokumente &amp; Wissen</h2>
        <p>{documentCount} {documentCount === 1 ? "Quelldokument" : "Quelldokumente"} · {ruleCount} {ruleCount === 1 ? "Regel" : "Regeln"}</p>
        <p className="muted">Die Quelldokumente finden Sie unter „Dokumente &amp; Wissen öffnen“. Die Liste „Dokumente“ weiter unten zeigt die zu diesem Objekt hochgeladenen Dateien.</p>
        <div className="actions"><Link className="btn" to={`/objekte/${propertyId}/wissen`}>Dokumente &amp; Wissen öffnen</Link></div>
      </section>

      <div className="[&_input]:min-w-0 [&_label]:min-w-0">
        <AttachmentsPanel propertyId={property.id} canWrite={isWrite} />
      </div>

      <MeterPanel key={property.id} propertyId={property.id} canWrite={isWrite} />

      <div className={headerRow}>
        <h2 id="einheiten" ref={unitsHeading} tabIndex={-1}>Einheiten</h2>
        {isWrite && <div className="actions">
          <Link className="btn max-w-full" to={`/objekte/${propertyId}/teilungserklaerung/import`}>
            Nachtrag oder Teilungserklärung einlesen
          </Link>
          <button className="btn btn--primary" onClick={event => openCreateUnit(event.currentTarget)}>
            + Neue Einheit
          </button>
        </div>}
      </div>

      {confirmation("unit")}

      {isWrite && showUnitForm && (
        <div ref={unitFormRef} className="card grid gap-4 [&>*]:!my-0">
          <h2>{editingUnit ? "Einheit bearbeiten" : "Neue Einheit anlegen"}</h2>
          <form onSubmit={handleUnitSubmit} className="select-caption-grid form-grid">
            <div>
              <label>
                Nummer *
                <input
                  type="text"
                  required
                  maxLength={50}
                  aria-invalid={unitNumberError !== null}
                  aria-describedby={unitNumberError ? "unit-number-error" : undefined}
                  value={unitForm.number}
                  onChange={(e) => {
                    setUnitNumberError(null);
                    setUnitForm({ ...unitForm, number: e.target.value });
                  }}
                />
              </label>
              {unitNumberError && <p id="unit-number-error" role="alert" className="error-text">{unitNumberError}</p>}
            </div>
            <label>
              Lage
              <input
                type="text"
                maxLength={255}
                value={unitForm.location}
                onChange={(e) => setUnitForm({ ...unitForm, location: e.target.value })}
              />
            </label>
            <label>
              Nutzungsart *
              <Select
                value={unitForm.usage_type}
                onChange={(e) => setUnitForm({ ...unitForm, usage_type: e.target.value as UsageType })}
              >
                {USAGE_TYPES.map((t) => (
                  <option key={t.value} value={t.value}>{t.label}</option>
                ))}
              </Select>
            </label>
            {([["area", "Fläche (m²)"], ["heated_area", "Beheizte Fläche (m²)"]] as const).map(([field, label]) => {
              const message = unitAreaError?.field === field ? unitAreaError.message : null;
              const errorId = `unit-${field}-error`;
              return (
                <div key={field}>
                  <label>
                    {label}
                    <input
                      type="text"
                      inputMode="decimal"
                      aria-invalid={message !== null}
                      aria-describedby={message ? errorId : undefined}
                      value={unitForm[field]}
                      onChange={(e) => {
                        if (message) setUnitAreaError(null);
                        setUnitForm({ ...unitForm, [field]: e.target.value });
                      }}
                    />
                  </label>
                  {message && <p id={errorId} role="alert" className="error-text">{message}</p>}
                </div>
              );
            })}
            {showMea && <div>
              <label>
                MEA (Miteigentumsanteil)
                <input
                  type="text"
                  inputMode="decimal"
                  aria-invalid={unitMeaError !== null}
                  aria-describedby={unitMeaError ? "unit-mea-error" : undefined}
                  value={unitForm.mea}
                  onChange={(e) => {
                    if (unitMeaError) setUnitMeaError(null);
                    setUnitForm({ ...unitForm, mea: e.target.value });
                  }}
                />
              </label>
              {unitMeaError && <p id="unit-mea-error" role="alert" className="error-text">{unitMeaError}</p>}
            </div>}
            <label>
              Gebäudeteil
              <input
                type="text"
                maxLength={255}
                value={unitForm.building_part}
                onChange={(e) => setUnitForm({ ...unitForm, building_part: e.target.value })}
              />
            </label>
            {unitFormError && <div className="form-full-width"><Notice tone="error" inView>{unitFormError}</Notice></div>}
            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={saving}>
                {saving ? "Speichern…" : "Speichern"}
              </button>
              <button type="button" className="btn" onClick={() => setShowUnitForm(false)}>
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {units.length === 0 ? (
        <div className="card grid gap-4 [&>*]:!my-0"><ListState flush loading={false} error={null} retry={reload} empty="Keine Einheiten vorhanden." /></div>
      ) : (
        <div className="card grid gap-4 [&>*]:!my-0">
          <DataTable wide>
            <thead>
              <tr>
                <th>Nr.</th>
                <th>Lage</th>
                <th>Typ</th>
                <th className="numeric">Fläche</th>
                <th className="numeric">Beheizte Fläche</th>
                <th>Gebäudeteil</th>
                <th className="numeric">MEA</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {units.map((u) => (
                <tr key={u.id}>
                  <td>
                    <Link to={`/objekte/${propertyId}/einheiten/${u.id}`} state={listReturnState} className="link">
                      <BreakableText>{u.number}</BreakableText>
                    </Link>
                  </td>
                  <td><BreakableText>{u.location || "—"}</BreakableText></td>
                  <td>{usageLabel(u.usage_type)}</td>
                  <td className="numeric">{u.area ? `${formatDecimal(u.area)}\u00a0m²` : "—"}</td>
                  <td className="numeric">{u.heated_area ? `${formatDecimal(u.heated_area)}\u00a0m²` : "—"}</td>
                  <td><BreakableText>{u.building_part || "—"}</BreakableText></td>
                  <td className="numeric">{formatLegalMea(u.mea, property)}</td>
                  <td>{isWrite && <div className="actions justify-end">
                    <button className="btn btn--small" onClick={event => openEditUnit(u, event.currentTarget)}>Bearbeiten</button>
                    {assignsOwners(property.management_type) && <Link className="btn btn--small" to={ownershipEntryPath(property.id, u.id)} state={listReturnState} aria-label={`Eigentümer zuweisen, Einheit ${u.number}`}>Eigentümer zuweisen</Link>}
                  </div>}</td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      )}
    </div>
  );
}
