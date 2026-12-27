import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { usageLabel } from "../lib/domainLabels";
import { DataTable } from "../components/ui/table";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Unit detail page -- shows ownership history and lease agreements.
 * Overlap errors from DB EXCLUDE constraints are displayed as user-friendly messages.
 */

import { useForwardListReturnState } from "../lib/listNavigation";
import { Fragment, useEffect, useState, useCallback, useRef } from "react";
import { useParams, Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import {
  getUnit,
  deleteUnit,
  deleteLease,
  getProperty,
  listOwnership,
  listLeases,
  listOwnerProfiles,
  listTenantProfiles,
  listPersons,
  createOwnership,
  patchOwnership,
  correctOwnership,
  createLease,
  patchLease,
  listLeaseRentChanges,
  createLeaseRentChange,
  createStaffelmieteRentChanges,
  previewIndexmieteRentChange,
  createIndexmieteRentChange,
} from "../api/endpoints";
import type { IndexmieteInput, IndexmietePreview } from "../api/endpoints";
import type {
  AdvanceMode,
  Unit,
  Property,
  OwnershipRecord,
  LeaseRecord,
  OwnerProfile,
  TenantProfile,
  Person,
  OwnershipCreate,
  LeaseCreate,
  LeaseUpdate,
  LeaseRentChange,
} from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { centsFromDecimal, formatDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { formatLegalMea, formatMeaShare } from "../lib/mea";
import { rentAmount } from "../lib/rentAmount";
import { amountInputValue } from "../lib/germanAmount";
import { ownershipEntryOwner } from "../lib/ownershipEntry";
import { useAuth } from "../auth/useAuth";
import { AttachmentsPanel } from "../components/AttachmentsPanel";
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "../components/ui/dialog";
import { Input, inputClassName } from "../components/ui/input";
import { HouseholdPanel } from "../components/HouseholdPanel";
import { MeterPanel } from "../components/MeterPanel";
import { LeaseDocuments } from "../components/LeaseDocuments";

import { MasterDataDelete } from "../components/MasterDataDelete";
import { useFormOpener } from "../components/openForm";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

interface OwnershipFormData {
  owner_profile_id: string;
  valid_from: string;
  valid_to: string;
  mea_share: string;
}

interface LeaseFormData {
  tenant_profile_id: string;
  valid_from: string;
  valid_to: string;
  base_rent: string;
  advance_payment: string;
  advance_mode: AdvanceMode | null;
  heating_advance_payment: string;
  deposit: string;
  notes: string;
}

function AdvanceModePicker({ mode, allowLegacy, disabled, onChange }: {
  mode: AdvanceMode | null;
  allowLegacy: boolean;
  disabled?: boolean;
  onChange: (mode: AdvanceMode | null) => void;
}) {
  return <label className="select-caption-stack">Vorauszahlungsart
    <Select aria-label="Vorauszahlungsart" value={mode ?? ""} disabled={disabled}
      onChange={event => onChange((event.target.value || null) as AdvanceMode | null)}>
      {allowLegacy && <option value="">Bisherige Vorauszahlungsart</option>}
      <option value="COMBINED">Gemeinsam inkl. Heizkosten</option>
      <option value="SEPARATE">Betriebs- und Heizkosten getrennt</option>
    </Select>
  </label>;
}

// A person whose profile or record the reader may not see: the page names that, never an identifier.
const UNKNOWN_NAME = "Name nicht verfügbar";

function advanceAmountLabel(mode: AdvanceMode | null | undefined) {
  return mode === "COMBINED" ? "Betriebskosten-Vorauszahlung inkl. Heizkosten (EUR)" : "Betriebskosten-Vorauszahlung (EUR)";
}

function advanceCell(rate: LeaseRecord | LeaseRentChange) {
  return rate.advance_mode === "COMBINED" ? `${formatMoney(centsFromDecimal(rate.advance_payment))} inkl. Heizkosten` : formatMoney(centsFromDecimal(rate.advance_payment));
}

export function UnitDetailPage() {
  const { propertyId, unitId } = useParams<{ propertyId: string; unitId: string }>();
  return <UnitDetailPageContent key={propertyId + ":" + unitId} propertyId={propertyId} unitId={unitId} />;
}

function UnitDetailPageContent({ propertyId, unitId }: { propertyId?: string; unitId?: string }) {
  const listReturnState = useForwardListReturnState("/objekte");
  const navigate = useNavigate();
  const location = useLocation();
  const { session } = useAuth();
  const canWriteOwnership = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";

  const requestVersion = useRef(0);
  const [unit, setUnit] = useState<Unit | null>(null);
  const [property, setProperty] = useState<Property | null>(null);
  const [ownerships, setOwnerships] = useState<OwnershipRecord[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [meterRevision, setMeterRevision] = useState(0);

  // Ownership form
  const [showOwnerForm, setShowOwnerForm] = useState(false);
  const [ownerForm, setOwnerForm] = useState<OwnershipFormData>({
    owner_profile_id: "", valid_from: "", valid_to: "", mea_share: "",
  });
  const [ownerFormError, setOwnerFormError] = useState<string | null>(null);
  const [savingOwner, setSavingOwner] = useState(false);
  const ownerMutationLock = useRef(false);
  const [ownerStatus, setOwnerStatus] = useState<string | null>(null);
  const [ownerSuggestion, setOwnerSuggestion] = useState<{ valid_from: string; mea_share: string } | null>(null);
  // The unit list and the person page open this form through the address (lib/ownershipEntry.ts).
  const [query, setQuery] = useSearchParams();
  const requestedOwner = useRef(ownershipEntryOwner(query));
  const { formRef: ownerFormRef, press: pressOwner } = useFormOpener(showOwnerForm);
  const ownerSelect = useRef<HTMLButtonElement>(null);
  const ownerFrom = useRef<HTMLInputElement>(null);
  const showEntryForm = useRef<"owner" | "date" | null>(null);

  // Lease form
  const [showLeaseForm, setShowLeaseForm] = useState(false);
  const [editingLease, setEditingLease] = useState<LeaseRecord | null>(null);
  const [leaseForm, setLeaseForm] = useState<LeaseFormData>({
    tenant_profile_id: "", valid_from: "", valid_to: "",
    base_rent: "", advance_payment: "", advance_mode: "SEPARATE", heating_advance_payment: "", deposit: "", notes: "",
  });
  const [leaseFormError, setLeaseFormError] = useState<string | null>(null);
  const [savingLease, setSavingLease] = useState(false);
  const [leaseStatus, setLeaseStatus] = useState<string | null>(null);
  const [invalidLeaseAmount, setInvalidLeaseAmount] = useState<string | null>(null);
  const { formRef: leaseFormRef, press: pressLease } = useFormOpener(showLeaseForm);

  const personName = useCallback((profilePersonId: string) => {
    const p = persons.find((pe) => pe.id === profilePersonId);
    return p ? `${p.first_name} ${p.last_name}`.trim() : UNKNOWN_NAME;
  }, [persons]);

  const ownerProfileLabel = useCallback((profileId: string) => {
    const profile = ownerProfiles.find((op) => op.id === profileId);
    if (!profile) return UNKNOWN_NAME;
    return personName(profile.person_id);
  }, [ownerProfiles, personName]);

  const tenantProfileLabel = useCallback((profileId: string) => {
    const profile = tenantProfiles.find((tp) => tp.id === profileId);
    if (!profile) return UNKNOWN_NAME;
    return personName(profile.person_id);
  }, [tenantProfiles, personName]);

  const reload = useCallback(() => {
    if (!unitId || !propertyId) return;
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    Promise.all([
      getUnit(unitId),
      getProperty(propertyId),
      listOwnership(unitId),
      listLeases(unitId),
      listOwnerProfiles(),
      listTenantProfiles(),
      listPersons(),
    ])
      .then(([u, p, oh, la, op, tp, pe]) => {
        if (version !== requestVersion.current) return;
        setUnit(u);
        setProperty(p);
        setOwnerships(oh);
        setLeases(la);
        setOwnerProfiles(op);
        setTenantProfiles(tp);
        setPersons(pe);
      })
      .catch((err) => {
        if (version !== requestVersion.current) return;
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) setUnit(null);
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (version === requestVersion.current) setLoading(false); });
  }, [unitId, propertyId]);

  const invalidateRequests = useCallback(() => { requestVersion.current++; }, []);
  useEffect(() => { reload(); return invalidateRequests; }, [reload, invalidateRequests]);

  // Once the unit and its owners are loaded, the address that asks for it opens the new-ownership form;
  // the request is consumed so that a reload or "Abbrechen" does not bring the form back.
  useEffect(() => {
    const requested = requestedOwner.current;
    if (requested === undefined || loading || !unit) return;
    requestedOwner.current = undefined;
    setQuery({}, { replace: true, state: location.state });
    if (!canWriteOwnership) return;
    const known = ownerProfiles.some(profile => profile.id === requested);
    setOwnerFormError(null);
    setOwnerForm({ owner_profile_id: known ? requested : "", valid_from: "", valid_to: "", mea_share: "" });
    showEntryForm.current = known ? "date" : "owner";
    setShowOwnerForm(true);
  }, [loading, unit, ownerProfiles, canWriteOwnership, setQuery, location.state]);
  useEffect(() => {
    if (!showOwnerForm || !showEntryForm.current) return;
    const target = showEntryForm.current === "date" ? ownerFrom.current : ownerSelect.current;
    showEntryForm.current = null;
    ownerFormRef.current?.scrollIntoView?.({ block: "start" });
    target?.focus({ preventScroll: true });
  }, [showOwnerForm, ownerFormRef]);

  async function handleOwnerSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!unitId || !canWriteOwnership || ownerMutationLock.current || !ownerForm.owner_profile_id) return;
    ownerMutationLock.current = true;
    setSavingOwner(true);
    setOwnerFormError(null);
    setOwnerStatus(null);
    setLeaseStatus(null);
    try {
      const body: OwnershipCreate = {
        unit_id: unitId,
        owner_profile_id: ownerForm.owner_profile_id,
        valid_from: ownerForm.valid_from,
      };
      if (ownerForm.valid_to) body.valid_to = ownerForm.valid_to;
      if (ownerForm.mea_share) body.mea_share = ownerForm.mea_share;
      await createOwnership(body);
      setOwnerStatus("Eigentum gespeichert.");
      setOwnerSuggestion(null);
      setShowOwnerForm(false);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setOwnerFormError(
          "Überschneidung: Für diese Einheit existiert bereits ein Eigentumseintrag im angegebenen Zeitraum. " +
          "Bitte wählen Sie einen anderen Zeitraum oder beenden Sie den bestehenden Eintrag zuerst."
        );
      } else {
        setOwnerFormError(errorMessage(err));
      }
    } finally {
      ownerMutationLock.current = false;
      setSavingOwner(false);
    }
  }

  async function handleLeaseSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!unitId || !canWriteOwnership) return;
    setLeaseFormError(null);
    setLeaseStatus(null);
    setOwnerStatus(null);
    setInvalidLeaseAmount(null);
    const amounts = {
      base_rent: rentAmount(leaseForm.base_rent),
      advance_payment: rentAmount(leaseForm.advance_payment),
      heating_advance_payment: leaseForm.advance_mode === "COMBINED" ? "0.00" : rentAmount(leaseForm.heating_advance_payment),
      deposit: leaseForm.deposit.trim() ? rentAmount(leaseForm.deposit) : null,
    };
    for (const [field, label] of [
      ["base_rent", "die Kaltmiete"], ["advance_payment", "die Betriebskosten-Vorauszahlung"],
      ["heating_advance_payment", "die Heizkosten-Vorauszahlung"], ["deposit", "die Kaution"],
    ] as const) {
      if (field === "deposit" && !leaseForm.deposit.trim()) continue;
      if (amounts[field] === null) {
        setInvalidLeaseAmount(field);
        setLeaseFormError(`Bitte geben Sie ${label} als gültigen EUR-Betrag ein.`);
        return;
      }
    }
    setSavingLease(true);
    try {
      const body: LeaseCreate = {
        unit_id: unitId,
        tenant_profile_id: leaseForm.tenant_profile_id,
        valid_from: leaseForm.valid_from,
        base_rent: amounts.base_rent!,
        advance_payment: amounts.advance_payment!,
        advance_mode: leaseForm.advance_mode,
        heating_advance_payment: amounts.heating_advance_payment!,
      };
      if (leaseForm.valid_to) body.valid_to = leaseForm.valid_to;
      if (amounts.deposit !== null) body.deposit = amounts.deposit;
      if (leaseForm.notes) body.notes = leaseForm.notes;
      if (editingLease) {
        const changes: LeaseUpdate = {
          valid_to: leaseForm.valid_to || null,
          notes: leaseForm.notes,
        };
        if (amounts.base_rent !== editingLease.base_rent) changes.base_rent = amounts.base_rent!;
        if (leaseForm.advance_mode && leaseForm.advance_mode !== editingLease.advance_mode) changes.advance_mode = leaseForm.advance_mode;
        if (amounts.advance_payment !== editingLease.advance_payment) changes.advance_payment = amounts.advance_payment!;
        if (amounts.heating_advance_payment !== editingLease.heating_advance_payment) changes.heating_advance_payment = amounts.heating_advance_payment!;
        if (amounts.deposit !== null && amounts.deposit !== editingLease.deposit) changes.deposit = amounts.deposit;
        await patchLease(editingLease.id, changes);
      } else {
        await createLease(body);
      }
      setLeaseStatus("Mietvertrag gespeichert.");
      setShowLeaseForm(false);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code !== "lease_end_conflicts_finalized_statement") {
        setLeaseFormError(
          editingLease
            ? "Änderung nicht möglich: Zeitraum überschneidet sich oder Beträge sind durch Buchungen bzw. Abrechnungen gesperrt. Ende und Notiz können separat geändert werden."
            : "Überschneidung: Bitte beenden Sie den bestehenden Vertrag zuerst."
        );
      } else {
        setLeaseFormError(errorMessage(err));
      }
    } finally {
      setSavingLease(false);
    }
  }

  if (loading && !unit) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!unit || !property) return (
    <div className="grid gap-6">
      <p><Link to={`/objekte/${propertyId}`} state={listReturnState} className="list-back-link link">&larr; Zum Objekt</Link></p>
      <h1>Einheit</h1>
      <ListState flush loading={false} error={error ?? "Einheit nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  return (
    <div className="grid gap-6 [&>*]:!my-0" style={{ overflowAnchor: "none" }}>
      <p>
        <Link to={`/objekte/${propertyId}`} state={listReturnState} className="list-back-link link">&larr; <BreakableText>{property.name}</BreakableText></Link>
      </p>
      <div className={headerRow}>
        <h1>Einheit <BreakableText>{unit.number}</BreakableText></h1>
        <div className="actions empty:hidden">
          {(session?.role === "OWNER_ADMIN" || session?.role === "CLERK") && <Link className="btn btn--primary" to={`/aufgaben?${new URLSearchParams({ property_id: property.id, unit_id: unit.id, create: "1" })}`}>Aufgabe anlegen</Link>}
          {canWriteOwnership && <MasterDataDelete entityId={unit.id} title="Einheit löschen" entityName={`Einheit ${unit.number}`} remove={deleteUnit} onDeleted={() => navigate(`/objekte/${encodeURIComponent(property.id)}`, { replace: true })} />}
        </div>
      </div>

      {error && <Notice tone="error">{error}</Notice>}

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Einheitsdaten</h2>
        <DataTable>
          <tbody>
            <tr><th scope="row">Nummer</th><td><BreakableText>{unit.number}</BreakableText></td></tr>
            <tr><th scope="row">Lage</th><td><BreakableText>{unit.location || "—"}</BreakableText></td></tr>
            <tr><th scope="row">Nutzungsart</th><td>{usageLabel(unit.usage_type)}</td></tr>
            <tr><th scope="row">Gebäudeteil</th><td><BreakableText>{unit.building_part || "—"}</BreakableText></td></tr>
            <tr><th scope="row">Fläche</th><td>{unit.area ? `${formatDecimal(unit.area)} m²` : "—"}</td></tr>
            <tr><th scope="row">Beheizte Fläche</th><td>{unit.heated_area ? `${formatDecimal(unit.heated_area)} m²` : "—"}</td></tr>
            <tr><th scope="row">MEA</th><td>{formatLegalMea(unit.mea, property)}</td></tr>
          </tbody>
        </DataTable>
      </div>

      <HouseholdPanel key={unit.id} unitId={unit.id} canWrite={canWriteOwnership} />

      <AttachmentsPanel propertyId={property.id} unitId={unit.id} canWrite={canWriteOwnership} />

      {/* Ownership History */}
      <MeterPanel key={`${unit.id}:${meterRevision}`} propertyId={property.id} unitId={unit.id} canWrite={canWriteOwnership} />

      <div className={headerRow}>
        <h2>Eigentümer-Historie</h2>
        {canWriteOwnership && <button className="btn btn--primary" disabled={savingOwner} onClick={event => {
          if (pressOwner(event.currentTarget, showOwnerForm)) return;
          setOwnerStatus(null);
          setOwnerFormError(null);
          setOwnerForm({ owner_profile_id: "", valid_from: ownerSuggestion?.valid_from ?? "", valid_to: "", mea_share: ownerSuggestion?.mea_share ?? "" });
          setShowOwnerForm(true);
        }}>
          + Eigentum
        </button>}
      </div>

      {ownerStatus && <Notice tone="success" sticky onClose={() => setOwnerStatus(null)}>{ownerStatus}</Notice>}

      {canWriteOwnership && showOwnerForm && (
        <div className="card grid gap-4 [&>*]:!my-0" ref={ownerFormRef}>
          <h2>Neues Eigentum anlegen</h2>
          {ownerProfiles.length === 0 && (
            <p className="empty-hint empty-hint--flush">
              Keine Person als Eigentümer gekennzeichnet. Unter <Link to="/personen" className="link underline">Personen</Link> → Rollen / Profile → „Als Eigentümer kennzeichnen“.
            </p>
          )}
          {ownerFormError && <Notice tone="error">{ownerFormError}</Notice>}
          <form onSubmit={handleOwnerSubmit} className="select-caption-grid form-grid">
            <label>
              Eigentümer *
              <Select
                ref={ownerSelect}
                aria-label="Eigentümer *"
                required
                value={ownerForm.owner_profile_id}
                onChange={(e) => setOwnerForm({ ...ownerForm, owner_profile_id: e.target.value })}
              >
                <option value="">Eigentümer wählen</option>
                {ownerProfiles.map((op) => (
                  <option key={op.id} value={op.id}>{personName(op.person_id)}</option>
                ))}
              </Select>
            </label>
            <label>
              Gültig ab *
              <DateField
                ref={ownerFrom}
                required
                value={ownerForm.valid_from}
                onChange={(e) => setOwnerForm({ ...ownerForm, valid_from: e.target.value })}
              />
            </label>
            <label>
              Gültig bis
              <DateField
                value={ownerForm.valid_to}
                onChange={(e) => setOwnerForm({ ...ownerForm, valid_to: e.target.value })}
              />
            </label>
            <label>
              MEA-Anteil
              <input
                type="text"
                inputMode="decimal"
                value={ownerForm.mea_share}
                onChange={(e) => setOwnerForm({ ...ownerForm, mea_share: e.target.value })}
              />
            </label>
            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={savingOwner}>
                {savingOwner ? "Speichern…" : "Speichern"}
              </button>
              <button type="button" className="btn" onClick={() => { setShowOwnerForm(false); setOwnerStatus(null); }}>
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {ownerships.length === 0 ? (
        <div className="card grid gap-4 [&>*]:!my-0"><ListState flush loading={false} error={null} retry={reload} empty="Keine Eigentumshistorie vorhanden." /></div>
      ) : (
        <div className="card grid gap-4 [&>*]:!my-0">
          <DataTable wide>
            <thead>
              <tr>
                <th>Eigentümer</th>
                <th>Von</th>
                <th>Bis</th>
                <th>MEA-Anteil</th>
                {canWriteOwnership && <th><span className="sr-only">Aktionen</span></th>}
              </tr>
            </thead>
            <tbody>
              {ownerships.map((o) => (
                <tr key={o.id} className={o.corrected_at ? "muted" : undefined}>
                  <td data-label="Eigentümer">
                    <BreakableText>{ownerProfileLabel(o.owner_profile_id)}</BreakableText>
                    {o.corrected_at && <div><span className="badge badge--superseded">Korrigiert</span> <small>am {formatDateTime(o.corrected_at)} von <BreakableText>{o.corrected_by_name ?? "unbekannt"}</BreakableText></small></div>}
                  </td>
                  <td data-label="Von">{formatDate(o.valid_from)}</td>
                  <td data-label="Bis">{o.valid_to ? formatDate(o.valid_to) : "offen"}</td>
                  <td data-label="MEA-Anteil">{formatMeaShare(o.mea_share)}</td>
                  {canWriteOwnership && <td data-label="">{!o.corrected_at && o.unit_id === unitId && <div className="actions justify-end">
                    {o.valid_to === null && <OwnershipEndAction
                      ownership={o}
                      ownerLabel={ownerProfileLabel(o.owner_profile_id)}
                      disabled={savingOwner}
                      onEnded={(ended, nextDay) => {
                        setOwnerships(previous => previous.map(row => row.id === ended.id ? ended : row));
                        setLeaseStatus(null);
                        setOwnerStatus(`Eigentum bis einschließlich ${ended.valid_to ? formatDate(ended.valid_to) : "—"} beendet. Neuen Eigentümer ab ${formatDate(nextDay)} bewusst auswählen und speichern.`);
                        setOwnerFormError(null);
                        const share = sharePrefill(o.mea_share ?? null);
                        setOwnerSuggestion({ valid_from: nextDay, mea_share: share });
                        setOwnerForm({ owner_profile_id: "", valid_from: nextDay, valid_to: "", mea_share: share });
                        setShowOwnerForm(true);
                      }}
                    />}
                    <OwnershipCorrectAction
                      ownership={o}
                      ownerLabel={ownerProfileLabel(o.owner_profile_id)}
                      disabled={savingOwner}
                      onCorrected={() => {
                        setLeaseStatus(null);
                        setOwnerStatus("Eintrag korrigiert. Der alte Eintrag bleibt als korrigiert sichtbar und geht in keine Berechnung mehr ein.");
                        setOwnerSuggestion(null);
                        reload();
                      }}
                    />
                  </div>}</td>}
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      )}

      {/* Lease Agreements */}
      <div className={headerRow}>
        <h2>Mietverträge</h2>
        {canWriteOwnership && <button className="btn btn--primary" onClick={event => {
          if (pressLease(event.currentTarget, showLeaseForm && !editingLease)) return;
          setLeaseStatus(null);
          setLeaseFormError(null);
          setEditingLease(null);
          setLeaseForm({
            tenant_profile_id: tenantProfiles[0]?.id ?? "",
            valid_from: "", valid_to: "",
            base_rent: "", advance_payment: "", advance_mode: "SEPARATE", heating_advance_payment: "", deposit: "", notes: "",
          });
          setShowLeaseForm(true);
        }}>
          + Mietvertrag
        </button>}
      </div>

      {leaseStatus && <Notice tone="success" sticky onClose={() => setLeaseStatus(null)}>{leaseStatus}</Notice>}
      {canWriteOwnership && showLeaseForm && (
        <div ref={leaseFormRef} className="card grid gap-4 [&>*]:!my-0">
          <h2>{editingLease ? "Mietvertrag bearbeiten / beenden" : "Neuen Mietvertrag anlegen"}</h2>
          {!editingLease && tenantProfiles.length === 0 && (
            <p className="empty-hint empty-hint--flush">
              Keine Person als Mieter gekennzeichnet. Unter <Link to="/personen" className="link underline">Personen</Link> → Rollen / Profile → „Als Mieter kennzeichnen“.
            </p>
          )}
          {leaseFormError && <div id="lease-form-error"><Notice tone="error">{leaseFormError}</Notice></div>}
          <form onSubmit={handleLeaseSubmit} className="select-caption-grid form-grid">
            <label>
              <span>Mieter *</span>
              <Select
                aria-label="Mieter *"
                required
                disabled={editingLease !== null}
                value={leaseForm.tenant_profile_id}
                onChange={(e) => setLeaseForm({ ...leaseForm, tenant_profile_id: e.target.value })}
              >
                <option value="">Mieter wählen</option>
                {tenantProfiles.map((tp) => (
                  <option key={tp.id} value={tp.id}>{personName(tp.person_id)}</option>
                ))}
              </Select>
            </label>
            <label>
              Vertragsbeginn *
              <DateField
                required
                disabled={editingLease !== null}
                value={leaseForm.valid_from}
                onChange={(e) => setLeaseForm({ ...leaseForm, valid_from: e.target.value })}
              />
            </label>
            <label>
              Vertragsende
              <DateField
                value={leaseForm.valid_to}
                onChange={(e) => setLeaseForm({ ...leaseForm, valid_to: e.target.value })}
              />
            </label>
            <label>
              Kaltmiete (EUR) *
              <input
                type="text"
                inputMode="decimal"
                required
                aria-invalid={leaseFormError !== null && invalidLeaseAmount === "base_rent"}
                aria-describedby={leaseFormError && invalidLeaseAmount === "base_rent" ? "lease-form-error" : undefined}
                value={leaseForm.base_rent}
                onChange={(e) => setLeaseForm({ ...leaseForm, base_rent: e.target.value })}
              />
            </label>
            <AdvanceModePicker mode={leaseForm.advance_mode} allowLegacy={Boolean(editingLease && !editingLease.advance_mode)}
              disabled={savingLease} onChange={mode => setLeaseForm({ ...leaseForm, advance_mode: mode })} />
            <label>
              {advanceAmountLabel(leaseForm.advance_mode)} *
              <input
                type="text"
                inputMode="decimal"
                required
                aria-invalid={leaseFormError !== null && invalidLeaseAmount === "advance_payment"}
                aria-describedby={leaseFormError && invalidLeaseAmount === "advance_payment" ? "lease-form-error" : undefined}
                value={leaseForm.advance_payment}
                onChange={(e) => setLeaseForm({ ...leaseForm, advance_payment: e.target.value })}
              />
            </label>
            {leaseForm.advance_mode !== "COMBINED" && <label>
              Heizkosten-Vorauszahlung (EUR) *
              <input type="text" inputMode="decimal" required placeholder="0,00" aria-invalid={leaseFormError !== null && invalidLeaseAmount === "heating_advance_payment"}
                aria-describedby={leaseFormError && invalidLeaseAmount === "heating_advance_payment" ? "lease-form-error" : undefined}
                value={leaseForm.heating_advance_payment}
                onChange={(e) => setLeaseForm({ ...leaseForm, heating_advance_payment: e.target.value })} />
            </label>}
            <label>
              Kaution (EUR)
              <input
                type="text"
                inputMode="decimal"
                aria-invalid={leaseFormError !== null && invalidLeaseAmount === "deposit"}
                aria-describedby={leaseFormError && invalidLeaseAmount === "deposit" ? "lease-form-error" : undefined}
                value={leaseForm.deposit}
                onChange={(e) => setLeaseForm({ ...leaseForm, deposit: e.target.value })}
              />
            </label>
            <label className="form-full-width">
              Notizen
              <textarea
                value={leaseForm.notes}
                onChange={(e) => setLeaseForm({ ...leaseForm, notes: e.target.value })}
                rows={2}
              />
            </label>
            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={savingLease}>
                {savingLease ? "Speichern…" : "Speichern"}
              </button>
              <button type="button" className="btn" onClick={() => setShowLeaseForm(false)}>
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {leases.length === 0 ? (
        <div className="card grid gap-4 [&>*]:!my-0"><ListState flush loading={false} error={null} retry={reload} empty="Keine Mietverträge vorhanden." /></div>
      ) : (
        <><div className="card grid gap-4 [&>*]:!my-0">
          <DataTable wide="xl">
            <thead>
              <tr>
                <th>Mieter</th>
                <th>Von</th>
                <th>Bis</th>
                <th className="numeric">Kaltmiete</th>
                <th className="numeric">Betriebskosten-Vorauszahlung</th>
                <th className="numeric">Heizkosten-Vorauszahlung</th>
                <th className="numeric">Kaution</th>
                <th><span className="sr-only">Aktionen</span></th>
              </tr>
            </thead>
            <tbody>
              {leases.map((la) => (
                <Fragment key={la.id}>
                  <tr>
                    <td><BreakableText>{tenantProfileLabel(la.tenant_profile_id)}</BreakableText></td>
                    <td>{formatDate(la.valid_from)}</td>
                    <td>{la.valid_to ? formatDate(la.valid_to) : "offen"}</td>
                    <td className="numeric">{formatMoney(centsFromDecimal(la.base_rent))}</td>
                    <td className="numeric">{advanceCell(la)}</td>
                    <td className="numeric">{la.advance_mode === "COMBINED" ? "—" : formatMoney(centsFromDecimal(la.heating_advance_payment))}</td>
                    <td className="numeric">{la.deposit != null ? formatMoney(centsFromDecimal(la.deposit)) : "—"}</td>
                    <td data-label=""><div className="actions justify-end xl:flex-nowrap [&_button]:whitespace-nowrap">
                      {canWriteOwnership && <button className="btn btn--small" onClick={event => {
                        if (pressLease(event.currentTarget, showLeaseForm && editingLease?.id === la.id)) return;
                        setLeaseStatus(null);
                        setEditingLease(la);
                        setLeaseFormError(null);
                        setLeaseForm({
                          tenant_profile_id: la.tenant_profile_id, valid_from: la.valid_from,
                          valid_to: la.valid_to ?? "", base_rent: amountInputValue(la.base_rent),
                          advance_payment: amountInputValue(la.advance_payment), advance_mode: la.advance_mode ?? null,
                          heating_advance_payment: amountInputValue(la.heating_advance_payment), deposit: amountInputValue(la.deposit), notes: la.notes,
                        });
                        setShowLeaseForm(true);
                      }}>Bearbeiten / beenden</button>}
                        {canWriteOwnership && <MasterDataDelete small entityId={la.id} title="Mietvertrag löschen" entityName={`Mietvertrag · Einheit ${unit.number} · ${tenantProfileLabel(la.tenant_profile_id)} · ${formatDate(la.valid_from)} bis ${la.valid_to ? formatDate(la.valid_to) : "offen"}`} remove={deleteLease} onDeleted={reload} />}
                    </div>
                    </td>
                  </tr>
                  <tr><td colSpan={8}>
                    <LeaseRentHistory lease={la} tenantLabel={tenantProfileLabel(la.tenant_profile_id)} />
                  </td></tr>
                </Fragment>
              ))}
            </tbody>
          </DataTable>
        </div>
          {leases.map(la => <LeaseDocuments key={la.id} leaseId={la.id} propertyId={property.id} unitId={unit.id} tenantLabel={tenantProfileLabel(la.tenant_profile_id)} canWrite={canWriteOwnership} onReadingsSaved={() => setMeterRevision(value => value + 1)} />)}
        </>
      )}
    </div>
  );
}

// Calendar-only arithmetic: API valid_to is inclusive; never send the exclusive DB bound.
function nextOwnershipDay(value: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  let [year, month, day] = value.split("-").map(Number);
  if (year < 1 || month < 1 || month > 12) return null;
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1];
  if (day < 1 || day > days) return null;
  day += 1;
  if (day > days) { day = 1; month += 1; }
  if (month > 12) { month = 1; year += 1; }
  if (year > 9999) return null;
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

function ownershipEndError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return "Keine Berechtigung, dieses Eigentum zu beenden.";
    if (error.status === 404) return "Eigentum nicht gefunden oder nicht zugänglich.";
    if (error.status === 409) return "Eigentum nicht beendet: Der Eintrag wurde inzwischen geändert oder ist gesperrt. Bitte Historie prüfen.";
    if (error.status === 422) return `Eigentum nicht beendet: Datum prüfen. ${error.message}`;
  }
  return errorMessage(error);
}

function OwnershipEndAction({ ownership, ownerLabel, disabled, onEnded }: {
  ownership: OwnershipRecord;
  ownerLabel: string;
  disabled: boolean;
  onEnded: (ended: OwnershipRecord, nextDay: string) => void;
}) {
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [open, setOpen] = useState(false);
  const [lastDay, setLastDay] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const mutationLock = useRef(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (mutationLock.current || disabled || !canWrite || ownership.valid_to !== null) return;
    setError(null);
    const nextDay = nextOwnershipDay(lastDay);
    if (!nextDay || lastDay < ownership.valid_from) {
      setError("Bitte einen gültigen letzten Eigentumstag ab Eigentumsbeginn eingeben, dessen Folgetag darstellbar ist (spätestens 9999-12-30).");
      return;
    }
    mutationLock.current = true;
    setSaving(true);
    try {
      const ended = await patchOwnership(ownership.id, { valid_to: lastDay });
      setOpen(false);
      onEnded(ended, nextDay);
    } catch (error) {
      setError(ownershipEndError(error));
    } finally {
      mutationLock.current = false;
      setSaving(false);
    }
  }

  return <>
    <button type="button" className="btn" disabled={disabled || saving} onClick={() => {
      setLastDay(""); setError(null); setOpen(true);
    }}>Eigentum beenden</button>
    <Dialog open={open} onOpenChange={next => { if (!mutationLock.current) setOpen(next); }}>
      <DialogContent>
        <DialogTitle>Eigentum beenden</DialogTitle>
        <DialogDescription>
          <BreakableText>{ownerLabel}</BreakableText> · Eigentum ab {formatDate(ownership.valid_from)} · MEA-Anteil {formatMeaShare(ownership.mea_share)}.
          Der letzte Eigentumstag gilt einschließlich. Eigentümer, Beginn und MEA bleiben unverändert.
          Anschließend neuen Eigentümer ab Folgetag auswählen und separat speichern.
        </DialogDescription>
        <form onSubmit={submit} noValidate>
          <label>Letzter Eigentumstag<DateField className={inputClassName} required min={ownership.valid_from} max="9999-12-30" value={lastDay} disabled={saving} onChange={event => setLastDay(event.target.value)} /></label>
          {error && <Notice tone="error">{error}</Notice>}
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary" disabled={saving}>Eigentum beenden</button>
            <button type="button" className="btn" disabled={saving} onClick={() => { if (!mutationLock.current) setOpen(false); }}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </>;
}

function sharePrefill(value: string | null): string {
  // The API returns the stored six decimals ("30.000000"); show what a person would type, with the form's decimal comma:
  // the API refuses a dot followed by three digits ("12.125") as a possible thousands dot (#1037).
  return value !== null && value.includes(".") ? value.replace(/\.?0+$/, "").replace(".", ",") : (value ?? "");
}

function OwnershipCorrectAction({ ownership, ownerLabel, disabled, onCorrected }: {
  ownership: OwnershipRecord;
  ownerLabel: string;
  disabled: boolean;
  onCorrected: () => void;
}) {
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [open, setOpen] = useState(false);
  const [validFrom, setValidFrom] = useState("");
  const [share, setShare] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const mutationLock = useRef(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (mutationLock.current || disabled || !canWrite || ownership.corrected_at) return;
    if (!validFrom) { setError("Bitte den Beginn des Eigentums eingeben."); return; }
    setError(null);
    mutationLock.current = true;
    setSaving(true);
    try {
      await correctOwnership(ownership.id, { valid_from: validFrom, mea_share: share.trim() || null });
      setOpen(false);
      onCorrected();
    } catch (cause) {
      setError(cause instanceof ApiError && cause.status === 403
        ? "Keine Berechtigung, diesen Eintrag zu korrigieren."
        : cause instanceof ApiError && cause.status === 404
          ? "Eintrag nicht gefunden oder nicht zugänglich."
          : errorMessage(cause));
    } finally {
      mutationLock.current = false;
      setSaving(false);
    }
  }

  return <>
    <button type="button" className="btn" disabled={disabled || saving} onClick={() => {
      setValidFrom(ownership.valid_from); setShare(sharePrefill(ownership.mea_share)); setError(null); setOpen(true);
    }}>Korrigieren</button>
    <Dialog open={open} onOpenChange={next => { if (!mutationLock.current) setOpen(next); }}>
      <DialogContent>
        <DialogTitle>Eintrag korrigieren</DialogTitle>
        <DialogDescription>
          <BreakableText>{ownerLabel}</BreakableText> · Eigentum ab {formatDate(ownership.valid_from)} · MEA-Anteil {formatMeaShare(ownership.mea_share)}.
          Der korrigierte Eintrag ersetzt diesen. Dieser bleibt als korrigiert sichtbar und geht in keine Berechnung mehr ein.
          Finalisierte Abrechnungen und Wirtschaftspläne werden nicht neu berechnet. Besteht für den Zeitraum ein finalisierter
          Wirtschaftsplan, kann das Hausgeld-Soll danach abgelehnt werden, bis Sie unter „Wirtschaftspläne“ mit „Korrektur erstellen“
          einen Korrektur-Wirtschaftsplan angelegt und finalisiert haben.
        </DialogDescription>
        <form onSubmit={submit} noValidate>
          <label>Eigentum ab<DateField className={inputClassName} required max={ownership.valid_to ?? undefined} value={validFrom} disabled={saving} onChange={event => setValidFrom(event.target.value)} /></label>
          <label>MEA-Anteil<Input type="text" inputMode="decimal" value={share} disabled={saving} onChange={event => setShare(event.target.value)} /></label>
          {error && <Notice tone="error">{error}</Notice>}
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary" disabled={saving}>Korrigierten Eintrag speichern</button>
            <button type="button" className="btn" disabled={saving} onClick={() => { if (!mutationLock.current) setOpen(false); }}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </>;
}

function rentDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}

function staffelPercentFraction(value: string): string | null {
  const match = /^(\d+)(?:[.,](\d+))?$/.exec(value.trim());
  if (!match || !/[1-9]/.test(value)) return null;
  // Divide by 100 as text, retaining even sub-cent percentage precision.
  const integer = match[1].replace(/^0+(?=\d)/, "").padStart(3, "0");
  const fraction = `${integer.slice(-2)}${match[2] ?? ""}`.replace(/0+$/, "");
  return `${integer.slice(0, -2)}.${fraction || "0"}`;
}

function rentIndex(value: string): string | null {
  const match = /^(\d+)(?:[.,](\d{1,6}))?$/.exec(value.trim());
  if (!match || !/[1-9]/.test(value)) return null;
  const integer = match[1].replace(/^0+(?=\d)/, "");
  const fraction = (match[2] ?? "").replace(/0+$/, "");
  return fraction ? `${integer}.${fraction}` : integer;
}

function rentChangeError(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 409) return "Mietänderung nicht gespeichert: Für dieses Datum besteht bereits eine Änderung oder der Vertrag ist inzwischen gesperrt. Bitte den Verlauf prüfen.";
    if (error.status === 422) return `Mietänderung nicht gespeichert: Datum und Beträge prüfen. ${error.message}`;
    if (error.status === 403) return "Keine Berechtigung, diese Mietänderung zu speichern.";
    if (error.status === 404) return "Mietvertrag nicht gefunden oder nicht zugänglich.";
  }
  return errorMessage(error);
}

function LeaseRentHistory({ lease, tenantLabel }: { lease: LeaseRecord; tenantLabel: string }) {
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [rows, setRows] = useState<LeaseRentChange[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [open, setOpen] = useState(false);
  const [validFrom, setValidFrom] = useState("");
  const [baseRent, setBaseRent] = useState(amountInputValue(lease.base_rent));
  const [advance, setAdvance] = useState(amountInputValue(lease.advance_payment));
  const [advanceMode, setAdvanceMode] = useState<AdvanceMode | null>(lease.advance_mode ?? null);
  const [heatingAdvance, setHeatingAdvance] = useState(amountInputValue(lease.heating_advance_payment));
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const mutationLock = useRef(false);
  const [staffelOpen, setStaffelOpen] = useState(false);
  const [staffelStart, setStaffelStart] = useState("");
  const [staffelMode, setStaffelMode] = useState<"amount" | "percent">("amount");
  const [staffelAmount, setStaffelAmount] = useState("");
  const [staffelPercent, setStaffelPercent] = useState("");
  const [staffelInterval, setStaffelInterval] = useState("12");
  const [staffelSteps, setStaffelSteps] = useState("3");
  const [indexOpen, setIndexOpen] = useState(false);
  const [indexInput, setIndexInput] = useState<IndexmieteInput>({ old_index: "", new_index: "", declaration_received_on: "" });
  const [indexPreview, setIndexPreview] = useState<IndexmietePreview | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadError(null);
    listLeaseRentChanges(lease.id)
      .then(result => { if (active) setRows(result); })
      .catch(error => { if (active) setLoadError(rentChangeError(error)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [lease.id, revision]);

  function rateAt(date: string) {
    return rows.filter(row => row.valid_from <= date).at(-1) ?? lease;
  }

  function selectDate(date: string) {
    setValidFrom(date);
    const rate = rateAt(date);
    setBaseRent(amountInputValue(rate.base_rent));
    setAdvance(amountInputValue(rate.advance_payment));
    setAdvanceMode(rate.advance_mode ?? null);
    setHeatingAdvance(amountInputValue(rate.heating_advance_payment));
    setFormError(null);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (mutationLock.current || !canWrite || loading || loadError) return;
    setFormError(null);
    // API lease.valid_to is the inclusive display date, not the exclusive DB boundary.
    if (!rentDate(validFrom) || validFrom < lease.valid_from || (lease.valid_to && validFrom > lease.valid_to)) {
      setFormError("Bitte ein gültiges Datum innerhalb des Mietvertrags angeben (Vertragsende einschließlich).");
      return;
    }
    if (rows.some(row => row.valid_from === validFrom)) {
      setFormError("Für dieses Datum besteht bereits eine Mietänderung.");
      return;
    }
    const base_rent = rentAmount(baseRent);
    const advance_payment = rentAmount(advance);
    const heating_advance_payment = advanceMode === "COMBINED" ? "0.00" : rentAmount(heatingAdvance);
    if (base_rent === null || advance_payment === null || heating_advance_payment === null) {
      setFormError("Bitte Kaltmiete und Vorauszahlungen als nicht negative EUR-Beträge mit höchstens zwei Nachkommastellen eingeben (maximal 999.999.999.999,99).");
      return;
    }
    mutationLock.current = true;
    setSaving(true);
    try {
      const row = await createLeaseRentChange(lease.id, { valid_from: validFrom, base_rent, advance_payment, heating_advance_payment,
        ...(advanceMode ? { advance_mode: advanceMode } : {}) });
      setRows(previous => [...previous, row].sort((a, b) => a.valid_from.localeCompare(b.valid_from)));
      setOpen(false);
      setRevision(previous => previous + 1);
    } catch (error) {
      setFormError(rentChangeError(error));
    } finally {
      mutationLock.current = false;
      setSaving(false);
    }
  }

  async function submitStaffel(event: React.FormEvent) {
    event.preventDefault();
    if (mutationLock.current || !canWrite || loading || loadError) return;
    setFormError(null);
    if (!rentDate(staffelStart) || staffelStart < lease.valid_from || (lease.valid_to && staffelStart > lease.valid_to)) {
      setFormError("Bitte ein gültiges Startdatum innerhalb des Mietvertrags angeben (Vertragsende einschließlich).");
      return;
    }
    if (!/^\d+$/.test(staffelInterval) || Number(staffelInterval) < 12 || Number(staffelInterval) > 120
      || !/^\d+$/.test(staffelSteps) || Number(staffelSteps) < 1 || Number(staffelSteps) > 50) {
      setFormError("Bitte ein Intervall von 12 bis 120 Monaten und 1 bis 50 Erhöhungen als ganze Zahlen eingeben.");
      return;
    }
    const amount = rentAmount(staffelAmount);
    const percent = staffelPercentFraction(staffelPercent);
    if (staffelMode === "amount" ? amount === null || amount === "0.00" : percent === null) {
      setFormError(staffelMode === "amount"
        ? "Bitte eine positive Erhöhung in EUR mit höchstens zwei Nachkommastellen eingeben (maximal 999.999.999.999,99)."
        : "Bitte eine positive Erhöhung in Prozent als Dezimalzahl eingeben (z. B. 5 oder 2,75).");
      return;
    }
    mutationLock.current = true;
    setSaving(true);
    try {
      const changes = await createStaffelmieteRentChanges(lease.id, {
        staffel_start_date: staffelStart,
        staffel_interval_months: Number(staffelInterval),
        staffel_steps: Number(staffelSteps),
        ...(staffelMode === "amount" ? { staffel_increase_amount: amount! } : { staffel_increase_percent: percent! }),
      });
      setRows(previous => [...previous, ...changes].sort((a, b) => a.valid_from.localeCompare(b.valid_from)));
      setStaffelOpen(false);
      setRevision(previous => previous + 1);
    } catch (error) {
      setFormError(rentChangeError(error));
    } finally {
      mutationLock.current = false;
      setSaving(false);
    }
  }

  function changeIndexInput(field: keyof IndexmieteInput, value: string) {
    if (mutationLock.current) return;
    setIndexInput(previous => ({ ...previous, [field]: value }));
    setIndexPreview(null);
    setFormError(null);
  }

  async function submitIndex(event?: React.FormEvent, adopt = false) {
    event?.preventDefault();
    if (mutationLock.current || !canWrite || loading || loadError) return;
    setFormError(null);
    const old_index = rentIndex(indexInput.old_index);
    const new_index = rentIndex(indexInput.new_index);
    if (old_index === null || new_index === null) {
      setFormError("Bitte beide VPI als positive Dezimalzahlen mit höchstens sechs Nachkommastellen eingeben.");
      return;
    }
    if (old_index === new_index) {
      setFormError("VPI alt und VPI neu müssen sich unterscheiden. Auch eine Indexsenkung ist möglich.");
      return;
    }
    if (!rentDate(indexInput.declaration_received_on)) {
      setFormError("Bitte ein gültiges Zugangsdatum der Erklärung eingeben.");
      return;
    }
    if (adopt && !indexPreview) return;
    const body = { ...indexInput, old_index, new_index };
    mutationLock.current = true;
    setSaving(true);
    try {
      if (adopt && indexPreview) {
        const row = await createIndexmieteRentChange(lease.id, {
          ...body,
          expected_base_rent: indexPreview.base_rent,
          expected_advance_payment: indexPreview.advance_payment,
          expected_previous_valid_from: indexPreview.previous_valid_from,
        });
        setRows(previous => [...previous, row].sort((a, b) => a.valid_from.localeCompare(b.valid_from)));
        setIndexPreview(null);
        setIndexOpen(false);
        setRevision(previous => previous + 1);
      } else {
        setIndexPreview(null);
        setIndexPreview(await previewIndexmieteRentChange(lease.id, body));
      }
    } catch (error) {
      setIndexPreview(null);
      setFormError(error instanceof ApiError && error.status === 409
        ? "Indexmiete nicht übernommen: Verlauf oder Vorschau geändert, zukünftige Mietänderung vorhanden oder Vertrag gesperrt. Bitte den Verlauf prüfen und erneut berechnen."
        : rentChangeError(error));
    } finally {
      mutationLock.current = false;
      setSaving(false);
    }
  }

  const source = rateAt(validFrom);
  const contractLabel = `${tenantLabel} · ${formatDate(lease.valid_from)} bis ${lease.valid_to ? formatDate(lease.valid_to) : "offen"}`;
  return <section className="grid gap-4 [&>*]:!my-0" aria-label={`Mietänderungen: ${contractLabel}`}>
    <h3>Mietänderungen · <BreakableText>{contractLabel}</BreakableText></h3>
    <p>Historische volle Monatsraten (Kaltmiete / Betriebskosten / Heizkosten). Die Beträge im Mietvertrag oben sind die Originalbeträge.</p>
    <DataTable wide aria-label={`Miethistorie: ${contractLabel}`}>
      <thead><tr><th>Gültig ab</th><th className="numeric">Kaltmiete (EUR)</th><th className="numeric">Betriebskosten-Vorauszahlung (EUR)</th><th className="numeric">Heizkosten-Vorauszahlung (EUR)</th><th>Quelle</th></tr></thead>
      <tbody>
        <tr><td>{formatDate(lease.valid_from)}</td><td className="numeric">{formatMoney(centsFromDecimal(lease.base_rent))}</td><td className="numeric">{advanceCell(lease)}</td><td className="numeric">{lease.advance_mode === "COMBINED" ? "—" : formatMoney(centsFromDecimal(lease.heating_advance_payment))}</td><td>Originalvertrag</td></tr>
        {rows.map(row => <tr key={row.id}><td>{formatDate(row.valid_from)}</td><td className="numeric">{formatMoney(centsFromDecimal(row.base_rent))}</td><td className="numeric">{advanceCell(row)}</td><td className="numeric">{row.advance_mode === "COMBINED" ? "—" : formatMoney(centsFromDecimal(row.heating_advance_payment))}</td><td>Mietänderung</td></tr>)}
      </tbody>
    </DataTable>
    <ListState flush loading={loading} error={loadError} retry={() => setRevision(previous => previous + 1)}
      empty={rows.length ? null : "Keine Mietänderungen vorhanden."} />
    <div className="actions">
      {canWrite && <button type="button" className="btn" disabled={saving || loading || Boolean(loadError)} onClick={() => {
        selectDate("");
        setOpen(true);
      }}>Miete ändern ab …</button>}
      {canWrite && <button type="button" className="btn" disabled={saving || loading || Boolean(loadError)} onClick={() => {
        setStaffelStart(""); setStaffelMode("amount"); setStaffelAmount(""); setStaffelPercent("");
        setStaffelInterval("12"); setStaffelSteps("3"); setFormError(null); setStaffelOpen(true);
      }}>Staffelmiete anlegen</button>}
      {canWrite && <button type="button" className="btn" disabled={saving || loading || Boolean(loadError)} onClick={() => {
        setIndexInput({ old_index: "", new_index: "", declaration_received_on: "" });
        setIndexPreview(null); setFormError(null); setIndexOpen(true);
      }}>Indexmiete berechnen</button>}
    </div>
    <Dialog open={indexOpen} onOpenChange={next => { if (!mutationLock.current) setIndexOpen(next); }}>
      <DialogContent>
        <DialogTitle>Indexmiete berechnen</DialogTitle>
        <DialogDescription>
          <BreakableText>{contractLabel}</BreakableText>. VPI alt und VPI neu manuell aus Destatis angeben und die gleiche VPI-Basis verwenden; kein automatischer Abruf.
          Voraussetzung sind eine schriftliche Indexmietvereinbarung und eine Erklärung in Textform; die rechtliche Prüfung liegt beim Betreiber.
          Das eingegebene Zugangsdatum ist kein Nachweis der Zustellung. Es erfolgt kein Versand und keine Erstellung einer Erklärung.
          Die neue Miete gilt ab dem ersten Tag des zweiten Monats nach Zugang (§ 557b BGB), frühestens nach einem Jahr unveränderter Miete.
          Auch Mietsenkungen sind möglich. Die Berechnung ist nur eine Vorschau und speichert noch keine Mietänderung.
          Die Übernahme ergänzt ausschließlich den Verlauf; Originalvertrag, Buchungen und finalisierte Dokumente bleiben unverändert. Keine Neuberechnung wird ausgelöst.
        </DialogDescription>
        <form onSubmit={event => { void submitIndex(event); }} noValidate>
          <label>VPI alt<Input inputMode="decimal" value={indexInput.old_index} disabled={saving} onChange={event => changeIndexInput("old_index", event.target.value)} /></label>
          <label>VPI neu<Input inputMode="decimal" value={indexInput.new_index} disabled={saving} onChange={event => changeIndexInput("new_index", event.target.value)} /></label>
          <label>Zugang der Erklärung<DateField className={inputClassName} value={indexInput.declaration_received_on} disabled={saving} onChange={event => changeIndexInput("declaration_received_on", event.target.value)} /></label>
          {indexPreview && <div role="status" aria-label="Indexmietvorschau">
            <p>Bisherige Kaltmiete: {formatMoney(centsFromDecimal(indexPreview.previous_base_rent))} (seit {formatDate(indexPreview.previous_valid_from)})</p>
            <p>Neue Kaltmiete: {formatMoney(centsFromDecimal(indexPreview.base_rent))}</p>
            <p>Vorauszahlungen unverändert: Betriebskosten {formatMoney(centsFromDecimal(indexPreview.advance_payment))}{rateAt(indexPreview.valid_from).advance_mode === "COMBINED"
              ? " inkl. Heizkosten" : ` / Heizkosten ${formatMoney(centsFromDecimal(indexPreview.heating_advance_payment))}`}</p>
            <p>Gültig ab: {formatDate(indexPreview.valid_from)}</p>
          </div>}
          {formError && <Notice tone="error">{formError}</Notice>}
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary" disabled={saving}>Berechnen</button>
            {indexPreview && <button type="button" className="btn btn--primary" disabled={saving} onClick={() => { void submitIndex(undefined, true); }}>Als Mietänderung übernehmen</button>}
            <button type="button" className="btn" disabled={saving} onClick={() => { if (!mutationLock.current) setIndexOpen(false); }}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={open} onOpenChange={next => { if (!mutationLock.current) setOpen(next); }}>
      <DialogContent>
        <DialogTitle>Miete ändern</DialogTitle>
        <DialogDescription>
          <BreakableText>{contractLabel}</BreakableText>. Neue volle Monatsrate ab Stichtag. Originalvertrag, Buchungen und finalisierte Dokumente werden nicht geändert; keine Neuberechnung wird ausgelöst.
        </DialogDescription>
        <form onSubmit={submit} noValidate className="select-caption-grid grid gap-4 [&>*]:!my-0">
          <label>Gültig ab<DateField className={inputClassName} value={validFrom} min={lease.valid_from} max={lease.valid_to ?? undefined} disabled={saving} onChange={event => selectDate(event.target.value)} /></label>
          <p>Vorbelegung: {source === lease ? "Originalvertrag" : `Mietänderung ab ${formatDate(source.valid_from)}`} · KALT {formatMoney(centsFromDecimal(source.base_rent))} / Betriebskosten {formatMoney(centsFromDecimal(source.advance_payment))}{source.advance_mode === "COMBINED" ? " inkl. Heizkosten" : ` / Heizkosten ${formatMoney(centsFromDecimal(source.heating_advance_payment))}`}. Bei Datumswechsel werden die gültigen Beträge neu vorbelegt.</p>
          <label>Kaltmiete (EUR)<Input inputMode="decimal" value={baseRent} disabled={saving} onChange={event => setBaseRent(event.target.value)} /></label>
          <AdvanceModePicker mode={advanceMode} allowLegacy={!source.advance_mode} disabled={saving} onChange={setAdvanceMode} />
          <label>{advanceAmountLabel(advanceMode)}<Input inputMode="decimal" value={advance} disabled={saving} onChange={event => setAdvance(event.target.value)} /></label>
          {advanceMode !== "COMBINED" && <label>Heizkosten-Vorauszahlung (EUR)<Input inputMode="decimal" value={heatingAdvance} disabled={saving} onChange={event => setHeatingAdvance(event.target.value)} /></label>}
          {formError && <Notice tone="error">{formError}</Notice>}
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary" disabled={saving}>Mietänderung speichern</button>
            <button type="button" className="btn" disabled={saving} onClick={() => setOpen(false)}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
    <Dialog open={staffelOpen} onOpenChange={next => { if (!mutationLock.current) setStaffelOpen(next); }}>
      <DialogContent>
        <DialogTitle>Staffelmiete anlegen</DialogTitle>
        <DialogDescription>
          <BreakableText>{contractLabel}</BreakableText>. Die erste Erhöhung gilt am Startdatum, weitere folgen im gewählten Monatsintervall, kalendarisch am Startdatum verankert.
          Grundlage ist die am Startdatum geltende Kaltmiete aus dem Verlauf; beide Vorauszahlungen bleiben unverändert.
          Mindestens zwölf Monate seit der letzten Mietänderung und zwischen den Stufen (§ 557a BGB).
          Prozent ist nur eine Rechenhilfe: Die schriftliche Vereinbarung muss Mieten oder Erhöhungen in Geldbeträgen ausweisen; eine rechtliche Prüfung der Miethöhe erfolgt hier nicht.
          Jede Stufe wird als unveränderliche historische Monatsrate gespeichert. Originalvertrag, Buchungen und finalisierte Dokumente bleiben unverändert; keine Neuberechnung wird ausgelöst.
        </DialogDescription>
        <form onSubmit={submitStaffel} noValidate className="select-caption-grid grid gap-4 [&>*]:!my-0">
          <label>Erste Erhöhung ab<DateField className={inputClassName} value={staffelStart} min={lease.valid_from} max={lease.valid_to ?? undefined} disabled={saving} onChange={event => setStaffelStart(event.target.value)} /></label>
          <label className="select-caption-stack">Erhöhungsart<Select value={staffelMode} disabled={saving} onChange={event => setStaffelMode(event.target.value as "amount" | "percent")}>
            <option value="amount">Fester EUR-Betrag</option><option value="percent">Prozent</option>
          </Select></label>
          {staffelMode === "amount"
            ? <label>Erhöhung (EUR)<Input inputMode="decimal" value={staffelAmount} disabled={saving} onChange={event => setStaffelAmount(event.target.value)} /></label>
            : <label>Erhöhung (%)<Input inputMode="decimal" value={staffelPercent} disabled={saving} onChange={event => setStaffelPercent(event.target.value)} /></label>}
          <label>Intervall (Monate)<Input type="number" min="12" max="120" step="1" value={staffelInterval} disabled={saving} onChange={event => setStaffelInterval(event.target.value)} /></label>
          <label>Anzahl Erhöhungen<Input type="number" min="1" max="50" step="1" value={staffelSteps} disabled={saving} onChange={event => setStaffelSteps(event.target.value)} /></label>
          {formError && <Notice tone="error">{formError}</Notice>}
          <div className="actions form-full-width">
            <button type="submit" className="btn btn--primary" disabled={saving}>Staffelmiete speichern</button>
            <button type="button" className="btn" disabled={saving} onClick={() => { if (!mutationLock.current) setStaffelOpen(false); }}>Abbrechen</button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  </section>;
}
