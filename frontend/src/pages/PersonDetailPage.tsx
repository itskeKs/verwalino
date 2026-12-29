import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { DataTable } from "../components/ui/table";
import { personName } from "../lib/personName";
/**
 * Person detail page -- shows contact info, bank data, and role profiles.
 * A person can be designated as owner, tenant, or vendor (Dienstleister).
 */

import { ListBackLink } from "../components/ListBackLink";
import { useEffect, useState, useCallback, useRef } from "react";
import { useParams, useNavigate } from "react-router-dom";
import {
  getPerson,
  deletePerson,
  listOwnerProfiles,
  listTenantProfiles,
  listVendors,
  createOwnerProfile,
  createTenantProfile,
  createVendor,
  updatePerson,
  updateVendor,
} from "../api/endpoints";
import type { Person, PersonCreate, OwnerProfile, TenantProfile, Vendor } from "../api/types";
import { formatIban } from "../lib/format";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { AttachmentsPanel } from "../components/AttachmentsPanel";
import { MasterDataEditor } from "../components/MasterDataEditor";
import { PersonForm, type PersonSaveRefusal } from "../components/PersonForm";
import { DsgvoPanel } from "../components/DsgvoPanel";
import { OwnerUnitsCard } from "../components/OwnerUnitsCard";

import { MasterDataDelete } from "../components/MasterDataDelete";
import { useFormOpener } from "../components/openForm";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

export function PersonDetailPage() {
  const { personId } = useParams<{ personId: string }>();
  return <PersonDetailPageContent key={personId} personId={personId} />;
}

function PersonDetailPageContent({ personId }: { personId?: string }) {
  const navigate = useNavigate();

  const { session } = useAuth();
  const isWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const requestVersion = useRef(0);
  const [person, setPerson] = useState<Person | null>(null);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState(false);
  // The confirmation of a save stands where its action is: at the top (the person), in „Rollen / Profile“ or with the service
  // provider details. A refused role action (`actionError`) stands in „Rollen / Profile“ too.
  const [success, setSuccess] = useState<{ text: string; at: "page" | "roles" | "vendor" } | null>(null);
  // „Bearbeiten“: the number of the opening, 0 while the form is closed (a new opening starts from the saved values).
  const [editOpening, setEditOpening] = useState(0);
  const [saveError, setSaveError] = useState<PersonSaveRefusal | null>(null);
  const { formRef, press: pressOpener } = useFormOpener(editOpening > 0);

  // Vendor form state
  const [showVendorForm, setShowVendorForm] = useState(false);
  const [vendorTaxId, setVendorTaxId] = useState("");
  const [vendorVatId, setVendorVatId] = useState("");

  const reload = useCallback(() => {
    if (!personId) return;
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    Promise.all([
      getPerson(personId),
      listOwnerProfiles(personId),
      listTenantProfiles(personId),
      listVendors(personId),
    ])
      .then(([p, op, tp, v]) => {
        if (version !== requestVersion.current) return;
        setPerson(p);
        setOwnerProfiles(op);
        setTenantProfiles(tp);
        setVendors(v);
      })
      .catch((err) => {
        if (version !== requestVersion.current) return;
        setSuccess(null);
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) setPerson(null);
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (version === requestVersion.current) setLoading(false); });
  }, [personId]);

  const invalidateRequests = useCallback(() => { requestVersion.current++; }, []);
  useEffect(() => { reload(); return invalidateRequests; }, [reload, invalidateRequests]);

  async function addOwnerProfile() {
    if (!personId) return;
    setSuccess(null);
    setActionLoading(true);
    setActionError(null);
    try {
      const profile = await createOwnerProfile(personId);
      setOwnerProfiles(current => [...current, profile]);
      setSuccess({ text: "Eigentümerprofil gespeichert.", at: "roles" });
      reload();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function addTenantProfile() {
    if (!personId) return;
    setSuccess(null);
    setActionLoading(true);
    setActionError(null);
    try {
      const profile = await createTenantProfile(personId);
      setTenantProfiles(current => [...current, profile]);
      setSuccess({ text: "Mieterprofil gespeichert.", at: "roles" });
      reload();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function savePerson(body: PersonCreate) {
    if (!personId) return;
    setSuccess(null);
    setActionLoading(true);
    setActionError(null);
    setSaveError(null);
    try {
      setPerson(await updatePerson(personId, body));
      setEditOpening(0);
      setSuccess({ text: "Person gespeichert.", at: "page" });
      reload();
    } catch (err) {
      setSaveError({ message: errorMessage(err), field: err instanceof ApiError ? (err.payload as { field?: string } | undefined)?.field : undefined });
    } finally {
      setActionLoading(false);
    }
  }

  async function handleVendorSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!personId) return;
    setSuccess(null);
    setActionLoading(true);
    setActionError(null);
    try {
      const vendor = await createVendor({
        person_id: personId,
        tax_id: vendorTaxId || undefined,
        vat_id: vendorVatId || undefined,
      });
      setVendors(current => [...current, vendor]);
      setSuccess({ text: "Dienstleister gespeichert.", at: "roles" });
      setShowVendorForm(false);
      setVendorTaxId("");
      setVendorVatId("");
      reload();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  if (loading && !person) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!person) return (
    <div className="grid gap-6">
      <p><ListBackLink to="/personen" className="link">&larr; Alle Personen</ListBackLink></p>
      <h1>Person</h1>
      <ListState flush loading={false} error={error ?? "Person nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const hasOwner = ownerProfiles.length > 0;
  const hasTenant = tenantProfiles.length > 0;
  const hasVendor = vendors.length > 0;
  const isAdmin = session?.role === "OWNER_ADMIN";
  const confirmation = (at: "page" | "roles" | "vendor") => success?.at === at
    && <Notice tone="success" confirmation onClose={() => setSuccess(null)}>{success.text}</Notice>;

  return (
    <div className="grid gap-6 [&>*]:!my-0" style={{ overflowAnchor: "none" }}>
      <p>
        <ListBackLink to="/personen" className="link">&larr; Alle Personen</ListBackLink>
      </p>
      <div className={headerRow}>
        <h1><BreakableText>{personName(person)}</BreakableText></h1>
        {isWrite && person.can_prepare && <div className="actions">
          <button type="button" className="btn" onClick={event => { setSuccess(null); if (!pressOpener(event.currentTarget, editOpening > 0)) { setSaveError(null); setEditOpening(n => n + 1); } }}>Bearbeiten</button>
          <MasterDataDelete entityId={person.id} title="Person löschen" entityName={personName(person)} remove={deletePerson} onDeleted={() => navigate("/personen", { replace: true })} />
        </div>}
      </div>

      {error && <Notice tone="error">{error}</Notice>}
      {confirmation("page")}

      {isWrite && person.can_prepare && editOpening > 0 && (
        <div ref={formRef}>
          <PersonForm key={editOpening} person={person} saving={actionLoading} error={saveError} onSubmit={savePerson} onCancel={() => setEditOpening(0)} />
        </div>
      )}

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Kontaktdaten</h2>
        <DataTable>
          <tbody>
            <tr><th scope="row">Vorname</th><td><BreakableText>{person.first_name || "—"}</BreakableText></td></tr>
            <tr><th scope="row">Nachname</th><td><BreakableText>{person.last_name}</BreakableText></td></tr>
            {person.company_name && <tr><th scope="row">Firma</th><td><BreakableText>{person.company_name}</BreakableText></td></tr>}
            <tr><th scope="row">E-Mail</th><td><BreakableText>{person.email ?? "—"}</BreakableText></td></tr>
            <tr><th scope="row">Telefon</th><td><BreakableText>{person.phone ?? "—"}</BreakableText></td></tr>
            <tr><th scope="row">Straße</th><td><BreakableText>{person.street || "—"}</BreakableText></td></tr>
            <tr><th scope="row">PLZ / Stadt</th><td><BreakableText>{[person.zip_code, person.city].filter(Boolean).join(" ") || "—"}</BreakableText></td></tr>
          </tbody>
        </DataTable>
      </div>

      {(person.iban || person.bic || person.bank_name) && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Bankdaten</h2>
          <DataTable>
            <tbody>
              <tr><th scope="row">IBAN</th><td>{person.iban ? formatIban(person.iban) : "—"}</td></tr>
              <tr><th scope="row">BIC</th><td><BreakableText>{person.bic ?? "—"}</BreakableText></td></tr>
              <tr><th scope="row">Bankname</th><td><BreakableText>{person.bank_name ?? "—"}</BreakableText></td></tr>
            </tbody>
          </DataTable>
        </div>
      )}

      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Rollen / Profile</h2>
        <div className="profile-badges">
          {hasOwner && <span className="badge badge--weg">Eigentümer</span>}
          {hasTenant && <span className="badge badge--miet">Mieter</span>}
          {hasVendor && <span className="badge badge--sev">Dienstleister</span>}
          {!hasOwner && !hasTenant && !hasVendor && (
            <span className="empty-hint">Keine Rolle zugewiesen.</span>
          )}
        </div>

        <div className="actions empty:hidden">
          {person.can_prepare && !hasOwner && (
            <button className="btn btn--small" onClick={addOwnerProfile} disabled={actionLoading}>
              Als Eigentümer kennzeichnen
            </button>
          )}
          {person.can_prepare && !hasTenant && (
            <button className="btn btn--small" onClick={addTenantProfile} disabled={actionLoading}>
              Als Mieter kennzeichnen
            </button>
          )}
          {isWrite && person.can_prepare && !hasVendor && !showVendorForm && (
            <button className="btn btn--small" onClick={() => setShowVendorForm(true)} disabled={actionLoading}>
              Als Dienstleister kennzeichnen
            </button>
          )}
        </div>
        {/* A refused designation or service provider stands where its confirmation would. */}
        {actionError && <Notice tone="error" inView>{actionError}</Notice>}
        {confirmation("roles")}

        {isWrite && person.can_prepare && showVendorForm && (
          <form onSubmit={handleVendorSubmit} className="form-grid">
            <label>
              Steuer-Nr.
              <input
                type="text"
                value={vendorTaxId}
                onChange={(e) => setVendorTaxId(e.target.value)}
              />
            </label>
            <label>
              USt-IdNr.
              <input
                type="text"
                value={vendorVatId}
                onChange={(e) => setVendorVatId(e.target.value)}
              />
            </label>
            <div className="actions form-full-width">
              <button type="submit" className="btn btn--primary" disabled={actionLoading}>
                Dienstleister anlegen
              </button>
              <button type="button" className="btn" onClick={() => setShowVendorForm(false)}>
                Abbrechen
              </button>
            </div>
          </form>
        )}
      </div>

      {hasOwner && <OwnerUnitsCard ownerProfileIds={ownerProfiles.map(profile => profile.id)} canAssign={isWrite && person.can_prepare} />}

      <AttachmentsPanel personId={person.id} canWrite={(session?.role === "OWNER_ADMIN" || session?.role === "CLERK") && person.can_prepare} />

      {isAdmin && personId && (
        <DsgvoPanel key={personId} personId={personId} canPrepare={person.can_prepare} canExport={person.can_export} onChanged={reload} />
      )}

      {hasVendor && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Dienstleister-Details</h2>
          {confirmation("vendor")}
          {vendors.map((v) => (
            <section key={v.id} className="grid gap-4 [&>*]:!my-0">
            {v.is_active === false && <p>Beendet</p>}
            {isWrite && person.can_prepare && <div className="actions"><MasterDataEditor title="Dienstleister bearbeiten"
              initial={{ tax_id: v.tax_id, vat_id: v.vat_id, notes: v.notes }}
              fields={[{ key: "tax_id", label: "Steuer-Nr.", maxLength: 20, nullable: true }, { key: "vat_id", label: "USt-IdNr.", maxLength: 20, nullable: true }, { key: "notes", label: "Notizen", maxLength: 1000 }]}
              save={changes => { setSuccess(null); return updateVendor(v.id, changes); }} onSaved={() => { setSuccess({ text: "Dienstleister gespeichert.", at: "vendor" }); reload(); }}
              active={v.is_active !== false} endLabel="Dienstleister beenden" setActive={is_active => { setSuccess(null); return updateVendor(v.id, { is_active }); }} /></div>}
            <DataTable>
              <tbody>
                <tr><th scope="row">Steuer-Nr.</th><td><BreakableText>{v.tax_id ?? "—"}</BreakableText></td></tr>
                <tr><th scope="row">USt-IdNr.</th><td><BreakableText>{v.vat_id ?? "—"}</BreakableText></td></tr>
                {v.notes && <tr><th scope="row">Notizen</th><td><BreakableText>{v.notes}</BreakableText></td></tr>}
              </tbody>
            </DataTable>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
