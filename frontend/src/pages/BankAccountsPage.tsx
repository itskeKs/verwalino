import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { Select } from "../components/ui/select";
/**
 * Bank accounts list page -- manage bank accounts per property.
 *
 * M6 prerequisite: payments require a bank_account (Vermoegenstrennungs-Anker).
 * Account types: LAUFEND (laufendes Konto), RUECKLAGE, KAUTION.
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useState, useCallback, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { formatIban } from "../lib/format";
import {
  listBankAccounts,
  createBankAccount,
  updateBankAccount,
} from "../api/endpoints";
import type { BankAccount, BankAccountCreate, BankAccountType, BankAccountUpdate } from "../api/types";
import { PropertySelector } from "../components/PropertySelector";
import { ApiError } from "../api/client";
import { MasterDataEditor } from "../components/MasterDataEditor";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { BankAccountScopeAssignment } from "../components/BankAccountScopeAssignment";
import "./BankAccountsPage.css";

const ACCOUNT_TYPE_LABELS: Record<string, string> = {
  LAUFEND: "Laufendes Konto",
  RUECKLAGE: "Rücklage",
  KAUTION: "Kaution",
};

const ACCOUNT_TYPE_CSS: Record<string, string> = {
  LAUFEND: "badge--confirmed",
  RUECKLAGE: "badge--misch",
  KAUTION: "badge--review",
};

const ACCOUNT_TYPE_OPTIONS: { value: BankAccountType; label: string }[] = [
  { value: "LAUFEND", label: "Laufendes Konto" },
  { value: "RUECKLAGE", label: "Rücklage" },
  { value: "KAUTION", label: "Kaution" },
];

function makeEmptyForm(): BankAccountCreate {
  return {
    property_id: "",
    account_type: "LAUFEND",
    label: "",
    iban: null,
    bic: null,
    bank_name: null,
  };
}

export function BankAccountsPage() {
  const [params] = useSearchParams();
  return <BankAccounts key={params.get("property_id") ?? ""} />;
}

function BankAccounts() {
  const listReturnState = useListReturnState();
  const { session } = useAuth();
  const canImport = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const canAssignScope = session?.role === "OWNER_ADMIN";
  const [searchParams, setSearchParams] = useSearchParams();
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [success, setSuccess] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<BankAccountCreate>(makeEmptyForm());
  const [ibanError, setIbanError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const requestVersion = useRef(0);
  const busyRef = useRef(false);

  const propertyFilter = searchParams.get("property_id") ?? "";
  const withoutScope = searchParams.get("ohne_abrechnungskreis") === "1";
  const shown = withoutScope ? accounts.filter(account => !account.accounting_scope_label) : accounts;

  const reload = useCallback(() => {
    const version = ++requestVersion.current;
    setLoading(true);
    setError(null);
    listBankAccounts(propertyFilter || undefined)
      .then(items => { if (version === requestVersion.current) { setAccounts(items); setLoaded(true); } })
      .catch((err) => {
        if (version !== requestVersion.current) return;
        if (err instanceof ApiError && [401, 403, 404].includes(err.status)) setAccounts([]);
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setError(err instanceof ApiError ? err.message : String(err));
        }
      })
      .finally(() => { if (version === requestVersion.current) setLoading(false); });
  }, [propertyFilter]);

  const invalidateRequests = useCallback(() => { requestVersion.current++; }, []);
  useEffect(() => {
    reload();
    return invalidateRequests;
  }, [reload, invalidateRequests]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  function openCreate() {
    if (busyRef.current) return;
    setError(null);
    setIbanError(null);
    setForm(makeEmptyForm());
    setShowForm(true);
  }

  async function saveAccount(id: string, changes: BankAccountUpdate) {
    setSuccess(null);
    const saved = await updateBankAccount(id, changes);
    setAccounts(current => current.map(account => account.id === id ? { ...account, ...saved } : account));
    return saved;
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canImport || busyRef.current) return;
    busyRef.current = true;
    const version = requestVersion.current;
    setSuccess(null);
    setSaving(true);
    setError(null);
    setIbanError(null);
    try {
      await createBankAccount(form);
      if (version !== requestVersion.current) return;
      setSuccess("Bankkonto gespeichert.");
      setShowForm(false);
      reload();
    } catch (err) {
      if (version !== requestVersion.current) return;
      if (err instanceof ApiError && (err.payload as { field?: string } | undefined)?.field === "iban") {
        setIbanError(err.message);
      } else if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      busyRef.current = false;
      setSaving(false);
    }
  }

  return (
    <div className="paged-list grid gap-6 [&>*]:!my-0" style={{ overflowAnchor: "none" }}>
      <div className={headerRow}>
        <h1>Bankkonten</h1>
        {canImport && <button className="btn btn--primary" onClick={openCreate}>
          + Neues Bankkonto
        </button>}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-end gap-2 [&>*]:!my-0 [&>.property-selector]:w-full min-[900px]:[&>.property-selector]:w-80">
        <PropertySelector label="Nach Objekt filtern" value={propertyFilter} onChange={value => setFilter("property_id", value)} />
        <label><input type="checkbox" checked={withoutScope} onChange={e => setFilter("ohne_abrechnungskreis", e.target.checked ? "1" : "")} /> Nur Konten ohne Abrechnungskreis</label>
      </div>

      {error && <ListState loading={false} error={error} retry={reload} empty={null} />}

      {canImport && showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neues Bankkonto anlegen</h2>
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid min-w-0 border-0 p-0 [&>*]:!my-0">
            <PropertySelector label="Objekt *" required value={form.property_id} emptyLabel="Objekt wählen" onChange={value => setForm({ ...form, accounting_scope_id: null, property_id: value })} />
            <label>
              Kontotyp *
              <Select
                aria-label="Kontotyp *"
                required
                value={form.account_type}
                onChange={(e) =>
                  setForm({ ...form, accounting_scope_id: null, account_type: e.target.value as BankAccountType })
                }
              >
                {ACCOUNT_TYPE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Bezeichnung *
              <input
                type="text"
                required
                value={form.label}
                onChange={(e) =>
                  setForm({ ...form, label: e.target.value })
                }
                placeholder="z. B. Girokonto Mietobjekt"
              />
            </label>
            <div>
              <label>
                {form.account_type === "LAUFEND" ? "IBAN *" : "IBAN"}
                <input
                  type="text"
                  aria-invalid={ibanError !== null}
                  aria-describedby={ibanError ? "bank-account-iban-error" : undefined}
                  value={form.iban ?? ""}
                  onChange={(e) => {
                    setIbanError(null);
                    setForm({ ...form, iban: e.target.value || null });
                  }}
                  placeholder="DE89 3704 0044 0532 0130 00"
                />
              </label>
              {ibanError && <p id="bank-account-iban-error" role="alert" className="error-text">{ibanError}</p>}
            </div>
            <label>
              BIC
              <input
                type="text"
                value={form.bic ?? ""}
                onChange={(e) =>
                  setForm({ ...form, bic: e.target.value || null })
                }
                placeholder="COBADEFFXXX"
              />
            </label>
            <label>
              Bank
              <input
                type="text"
                value={form.bank_name ?? ""}
                onChange={(e) =>
                  setForm({ ...form, bank_name: e.target.value || null })
                }
                placeholder="Commerzbank"
              />
            </label>
            <div className="form-full-width empty:hidden"><AccountingScopeSelector key={`${form.property_id}:${form.account_type}`} kind={form.account_type === "KAUTION" ? "MIET" : form.account_type === "RUECKLAGE" ? "WEG" : undefined} propertyId={form.property_id} explainNone value={form.accounting_scope_id} onChange={id => setForm({ ...form, accounting_scope_id: id })} /></div>
            <div className="form-actions [&>*]:!my-0">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saving}
              >
                {saving ? "Speichern…" : "Speichern"}
              </button>
              <button
                type="button"
                className="btn"
                disabled={saving}
                onClick={() => setShowForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {success && <Notice tone="success" sticky onClose={() => setSuccess(null)}>{success}</Notice>}
      {(!error || shown.length > 0) && <div className="card grid gap-4 [&>*]:!my-0 bank-account-list">
        {loading && !loaded ? (
          <ListState loading error={null} empty={null} />
        ) : shown.length === 0 ? (
          <ListState loading={false} error={null} empty={accounts.length === 0 ? "Keine Bankkonten vorhanden." : "Alle Bankkonten haben einen Abrechnungskreis."} flush />
        ) : (
          <DataTable wide>
            <thead>
              <tr>
                <th className="account-cell">Bezeichnung</th>
                <th className="account-cell">Objekt</th>
                <th className="account-cell">Kontotyp</th>
                <th className="account-cell">Abrechnungskreis</th>
                <th className="account-cell">IBAN</th>
                <th className="account-cell">Bank</th>
                <th className="account-cell">Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((a) => (
                <tr key={a.id}>
                  <td className="account-cell" data-label="Bezeichnung"><strong className="cell-name">{a.label}</strong>{a.is_active === false && <span className="badge">Beendet</span>}</td>
                  <td className="account-cell" data-label="Objekt"><span className="cell-name">{a.property_name ?? "Objekt nicht verfügbar"}</span></td>
                  <td className="account-cell" data-label="Kontotyp">
                    <span className={`badge ${ACCOUNT_TYPE_CSS[a.account_type] ?? ""}`}>
                      {ACCOUNT_TYPE_LABELS[a.account_type] ?? "—"}
                    </span>
                  </td>
                  <td className="account-cell" data-label="Abrechnungskreis">{a.accounting_scope_label ? <span className="cell-name">{a.accounting_scope_label}</span> : <span className="badge badge--review">Nicht zugeordnet</span>}</td>
                  <td className="account-cell" data-label="IBAN">
                    {a.iban ? <span className="min-[1280px]:whitespace-nowrap">{formatIban(a.iban)}</span> : "—"}
                  </td>
                  <td className="account-cell" data-label="Bank">{a.bank_name ? <span className="cell-name">{a.bank_name}</span> : "—"}</td>
                  <td className="account-cell">
                    <div className="actions [&>*]:!my-0">
                      <Link className="btn" to={`/bankkonten/${a.id}/umsaetze`} state={listReturnState}>Umsätze</Link>
                      {canImport && <MasterDataEditor key={`${propertyFilter}:${a.id}`} title="Bankkonto bearbeiten"
                        initial={{ label: a.label, iban: a.iban, bic: a.bic, bank_name: a.bank_name }}
                        fields={[{ key: "label", label: "Bezeichnung", maxLength: 255 }, { key: "iban", label: "IBAN", maxLength: 34, nullable: true }, { key: "bic", label: "BIC", maxLength: 11, nullable: true }, { key: "bank_name", label: "Bank", maxLength: 255, nullable: true }]}
                        save={changes => saveAccount(a.id, changes)} onSaved={() => { setSuccess("Bankkonto gespeichert."); reload(); }}
                        active={a.is_active !== false} endLabel="Bankkonto beenden" setActive={is_active => saveAccount(a.id, { is_active })}
                        description="Bezeichnung und Bankdaten bearbeiten. Bereits verwendete IBAN/BIC können nicht geändert werden; eine Umbenennung ändert keine SEPA-Daten." />}

                      {canAssignScope && !a.accounting_scope_label && <BankAccountScopeAssignment account={a}
                        onAssigned={() => { setSuccess("Abrechnungskreis zugeordnet."); reload(); }} />}
                      {canImport && a.is_active !== false && <Link className="btn" to={`/bankkonten/${a.id}/umsaetze?import=1`} state={listReturnState}>Kontoauszug importieren</Link>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        )}
      </div>}
    </div>
  );
}
