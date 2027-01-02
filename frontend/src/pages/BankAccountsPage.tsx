import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { Select } from "../components/ui/select";
/**
 * Bank accounts list page -- manage bank accounts per property.
 *
 * M6 prerequisite: payments require a bank_account (Vermoegenstrennungs-Anker).
 * Account types: LAUFEND (laufendes Konto), RUECKLAGE, KAUTION.
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useLayoutEffect, useState, useCallback, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { formatIban } from "../lib/format";
import { bankAccountTypeLabels } from "../lib/domainLabels";
import {
  listBankAccounts,
  createBankAccount,
  updateBankAccount,
} from "../api/endpoints";
import type { BankAccount, BankAccountCreate, BankAccountType, BankAccountUpdate } from "../api/types";
import { PropertySelector } from "../components/PropertySelector";
import { ApiError, errorMessage } from "../api/client";
import { MasterDataEditor } from "../components/MasterDataEditor";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { BankAccountScopeAssignment } from "../components/BankAccountScopeAssignment";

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
  const createButton = useRef<HTMLButtonElement>(null);
  const createForm = useRef<HTMLFormElement>(null);
  const restoreCreateFocus = useRef(false);

  const requestVersion = useRef(0);
  const busyRef = useRef(false);

  const propertyFilter = searchParams.get("property_id") ?? "";
  const withoutScope = searchParams.get("ohne_abrechnungskreis") === "1";
  const shown = withoutScope ? accounts.filter(account => !account.accounting_scope_label) : accounts;
  // The longest printed IBAN of the list, which the IBAN column asks room for.
  const ibanLength = Math.max(0, ...shown.map(account => account.iban ? formatIban(account.iban).length : 0));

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
          setError(errorMessage(err));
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

  // „Speichern“ and „Abbrechen“ leave with the form: the focus goes back to the button that opened it, and a page that was
  // scrolled to the form brings the button into view with it.
  useLayoutEffect(() => {
    if (showForm || !restoreCreateFocus.current) return;
    restoreCreateFocus.current = false;
    createButton.current?.focus();
  }, [showForm]);

  function closeCreate() {
    restoreCreateFocus.current = true;
    setShowForm(false);
  }

  function openCreate() {
    if (busyRef.current) return;
    // The form is already open: what was typed stays, and the reader is taken to its first field.
    if (showForm) {
      const first = createForm.current?.querySelector<HTMLElement>("input, select, textarea, [role=combobox]");
      first?.focus({ preventScroll: true });
      first?.scrollIntoView?.({ block: "center" });
      return;
    }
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
      closeCreate();
      reload();
    } catch (err) {
      if (version !== requestVersion.current) return;
      if (err instanceof ApiError && (err.payload as { field?: string } | undefined)?.field === "iban") {
        setIbanError(err.message);
      } else {
        setError(errorMessage(err));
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
        {canImport && <button ref={createButton} className="btn btn--primary" onClick={openCreate}>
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
          <form ref={createForm} onSubmit={handleSubmit} className="select-caption-grid form-grid min-w-0 border-0 p-0 [&>*]:!my-0">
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
                onClick={closeCreate}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {success && <Notice tone="success" confirmation onClose={() => setSuccess(null)}>{success}</Notice>}
      {(!error || shown.length > 0) && <div className="card grid gap-4 [&>*]:!my-0">
        {loading && !loaded ? (
          <ListState loading error={null} empty={null} />
        ) : shown.length === 0 ? (
          <ListState loading={false} error={null} empty={accounts.length === 0 ? "Keine Bankkonten vorhanden." : "Alle Bankkonten haben einen Abrechnungskreis."} flush />
        ) : (
          <DataTable wide="xl">
            {/* From 1280 px the IBAN column asks for the width of the printed IBAN: it stands on one line while the words of the other
                columns leave that room, and wraps between its groups when they do not, instead of widening the table past its card.
                One `ch` per character is enough for one line: the narrow spaces make up for the letters, which are wider than a digit. */}
            <colgroup>
              <col span={3} />
              <col style={ibanLength ? { width: `calc(${ibanLength}ch + 24px)` } : undefined} />
              <col span={2} />
            </colgroup>
            <thead>
              <tr>
                <th>Bezeichnung</th>
                <th>Objekt und Abrechnungskreis</th>
                <th>Kontotyp</th>
                <th>IBAN</th>
                <th>Bank</th>
                <th>Aktionen</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((a) => (
                <tr key={a.id}>
                  <td data-label="Bezeichnung"><span className="flex flex-wrap items-center gap-2"><strong><BreakableText>{a.label}</BreakableText></strong>{a.is_active === false && <span className="badge">Beendet</span>}</span></td>
                  <td data-label="Objekt und Abrechnungskreis">
                    <div className="grid justify-items-start gap-2">
                      <span><BreakableText>{a.property_name ?? "Objekt nicht verfügbar"}</BreakableText></span>
                      {a.accounting_scope_label ? <span className="muted"><BreakableText>{a.accounting_scope_label}</BreakableText></span> : <span className="badge badge--review">Nicht zugeordnet</span>}
                    </div>
                  </td>
                  <td data-label="Kontotyp">
                    <span className={`badge ${ACCOUNT_TYPE_CSS[a.account_type] ?? ""}`}>
                      {bankAccountTypeLabels[a.account_type] ?? "—"}
                    </span>
                  </td>
                  <td data-label="IBAN">
                    {a.iban ? formatIban(a.iban) : "—"}
                  </td>
                  <td data-label="Bank">{a.bank_name ? <BreakableText>{a.bank_name}</BreakableText> : "—"}</td>
                  <td>
                    {/* From 1280 px the actions are one column as wide as the longest label, so no label is squeezed and no button is
                        stretched; a refusal fills that column without widening it. */}
                    <div className="actions [&>*]:!my-0 xl:!grid xl:grid-cols-[max-content] xl:justify-items-start xl:[&>.ui-notice]:w-0 xl:[&>.ui-notice]:min-w-full">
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
