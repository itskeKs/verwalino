import { headerRow, keyValue } from "../lib/utils";
import { centsFromDecimal, formatDate, formatMoney, formatMonthYear } from "../lib/format";
import { paymentStatusLabels, paymentDirectionLabels } from "../lib/domainLabels";
import { ListBackLink } from "../components/ListBackLink";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { DateField } from "../components/ui/date-field";
import { MonthSelect } from "../components/ui/month-select";
import { Select } from "../components/ui/select";
import { personName } from "../lib/personName";
/**
 * Payments list page -- Zahlungen with filters, creation form, and navigation
 * to detail view.
 *
 * M6 Zahlungen: payment CRUD + book/reverse lifecycle.
 * Status badges: Entwurf (draft) / Gebucht (booked).
 * Storno chain visible in the list (reversed-by / reverses links).
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useState, useCallback, useRef } from "react";
import { Link, useLocation, useSearchParams, useNavigate } from "react-router-dom";
import {
  exportPaymentsCsv,
  listPayments,
  listBankAccounts,
  listProperties,
  listLeases,
  listTenantProfiles,
  listOwnerProfiles,
  listPersons,
  listUnits,
  listOwnership,
  createPayment,
} from "../api/endpoints";
import type {
  Payment,
  PaymentCreate,
  PaymentMutationResult,
  PaymentDirection,
  BankAccount,
  Property,
  LeaseRecord,
  TenantProfile,
  OwnerProfile,
  Person,
  Unit,
  OwnershipRecord,
} from "../api/types";
import type { PaymentListQuery } from "../api/endpoints";
import { ApiError, errorMessage } from "../api/client";
import { amountReader } from "../lib/germanAmount";
import { PaymentAccountWarning } from "../components/PaymentAccountWarning";
import { ReserveEvidenceFields } from "../components/ReserveEvidenceFields";
import { PaymentUnitSelect } from "../components/PaymentUnitSelect";
import { SepaExport } from "../components/SepaExport";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";
import { chosenUnit, unitsHeldBy } from "../lib/paymentUnit";

const STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Alle Status" },
  ...Object.entries(paymentStatusLabels).map(([value, label]) => ({ value, label })),
];

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  booked: "badge--confirmed",
  cancelled: "badge--superseded",
};

const PAYMENT_TYPE_OPTIONS = Object.entries(PAYMENT_TYPE_LABELS).map(([value, label]) => ({ value, label }));

// Tenant-bound types: counterparty = tenant
const TENANT_TYPES = new Set(["KALTMIETE", "NK_VORAUSZAHLUNG", "HK_VORAUSZAHLUNG", "KAUTION"]);

function makeEmptyForm(): PaymentCreate {
  return {
    bank_account_id: "",
    direction: "IN",
    amount: "",
    value_date: "",
    payment_type: "KALTMIETE",
    tenant_profile_id: null,
    owner_profile_id: null,
    lease_agreement_id: null,
    period_year: null,
    period_month: null,
    note: null,
  };
}

export function PaymentsPage() {
  const listReturnState = useListReturnState();
  const [showSepa, setShowSepa] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  // The result of discarding a draft on its detail page arrives with the navigation and is not kept in the history entry.
  const [notice, setNotice] = useState<string | null>(() => (location.state as { notice?: string } | null)?.notice ?? null);
  useEffect(() => {
    if ((location.state as { notice?: string } | null)?.notice) navigate(location, { replace: true, state: listReturnState?.listSearch ? listReturnState : null });
  }, [location, navigate, listReturnState]);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [bankAccounts, setBankAccounts] = useState<BankAccount[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [ownership, setOwnership] = useState<OwnershipRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [listRevision, setListRevision] = useState(0);
  const [showForm, setShowForm] = useState(false);
  const [savedDraft, setSavedDraft] = useState<PaymentMutationResult | null>(null);
  const [form, setForm] = useState<PaymentCreate>(makeEmptyForm());
  const [formError, setFormError] = useState<string | null>(null);
  const [amountError, setAmountError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loaded, setLoaded] = useState<{ query: PaymentListQuery; key: string } | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const lifecycle = useRef({ mounted: false, generation: 0, downloading: false });

  useEffect(() => {
    const state = lifecycle.current;
    state.mounted = true;
    return () => { state.mounted = false; state.generation++; };
  }, []);

  const statusFilter = searchParams.get("status") ?? "";
  const accountFilter = searchParams.get("bank_account_id") ?? "";
  const typeFilter = searchParams.get("payment_type") ?? "";
  const queryKey = JSON.stringify([statusFilter, accountFilter, typeFilter]);

  const reload = useCallback(() => {
    const generation = ++lifecycle.current.generation;
    const current = () => lifecycle.current.mounted && lifecycle.current.generation === generation;
    lifecycle.current.downloading = false;
    setDownloading(false);
    setDownloadError(null);
    setLoaded(null);
    setLoading(true);
    setError(null);
    const params: PaymentListQuery = {};
    if (statusFilter) params.status = statusFilter;
    if (accountFilter) params.bank_account_id = accountFilter;
    if (typeFilter) params.payment_type = typeFilter;
    Promise.all([
      listPayments(params),
      listBankAccounts(),
      listProperties(),
      listLeases(),
      listTenantProfiles(),
      listOwnerProfiles(),
      listPersons(),
      listUnits(),
      listOwnership(),
    ])
      .then(([pay, ba, prop, lease, tp, op, per, unitRows, ownershipRows]) => {
        if (!current()) return;
        setLoaded({ query: params, key: queryKey });
        setPayments(pay);
        setBankAccounts(ba);
        setProperties(prop);
        setLeases(lease);
        setTenantProfiles(tp);
        setOwnerProfiles(op);
        setPersons(per);
        setUnits(unitRows);
        setOwnership(ownershipRows);
      })
      .catch((err) => {
        if (!current()) return;
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => { if (current()) setLoading(false); });
  }, [statusFilter, accountFilter, typeFilter, queryKey]);

  useEffect(() => {
    reload();
  }, [reload, listRevision]);

  function setFilter(key: string, value: string) {
    if ((searchParams.get(key) ?? "") === value) return;
    // Invalidate synchronously, before the URL update's next effect can run.
    lifecycle.current.generation++;
    lifecycle.current.downloading = false;
    setLoaded(null);
    setLoading(true);
    setDownloading(false);
    setDownloadError(null);
    setError(null);
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  const currentDataset = loaded !== null && loaded.key === queryKey && !loading && !error;

  async function downloadCsv() {
    if (!currentDataset || !loaded || !lifecycle.current.mounted || lifecycle.current.downloading) return;
    const generation = lifecycle.current.generation;
    const current = () => lifecycle.current.mounted && lifecycle.current.generation === generation;
    lifecycle.current.downloading = true;
    setDownloading(true);
    setDownloadError(null);
    try {
      const blob = await exportPaymentsCsv(loaded.query);
      if (!current()) return;
      const anchor = document.createElement("a");
      const url = URL.createObjectURL(blob);
      try {
        anchor.href = url;
        anchor.download = "zahlungen.csv";
        document.body.append(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(url);
      }
    } catch (reason) {
      // A lost request (a TypeError of fetch) already says to try again.
      if (current()) setDownloadError(`${errorMessage(reason)}${reason instanceof TypeError ? "" : " Bitte CSV herunterladen erneut versuchen."}`);
    } finally {
      if (current()) { lifecycle.current.downloading = false; setDownloading(false); }
    }
  }

  function getAccountLabel(id: string): string {
    const a = bankAccounts.find((ba) => ba.id === id);
    if (!a) return "—";
    const prop = properties.find((p) => p.id === a.property_id);
    const propName = prop ? prop.name : "";
    return `${a.label}${propName ? ` (${propName})` : ""}`;
  }

  function getPersonName(personId: string): string {
    return personName(persons.find((p) => p.id === personId));
  }

  function getCounterpartyName(payment: Payment): string {
    if (payment.tenant_profile_id) {
      const tp = tenantProfiles.find((t) => t.id === payment.tenant_profile_id);
      return tp ? getPersonName(tp.person_id) : "—";
    }
    if (payment.owner_profile_id) {
      const op = ownerProfiles.find((o) => o.id === payment.owner_profile_id);
      return op ? getPersonName(op.person_id) : "—";
    }
    return "—";
  }

  function getUnitNumber(id: string): string {
    return units.find((unit) => unit.id === id)?.number ?? "—";
  }

  function openCreate() {
    setSavedDraft(null);
    setFormError(null);
    setAmountError(null);
    setForm(makeEmptyForm());
    setShowForm(true);
  }

  // A new payment or SEPA file starts only on an open account; the filter keeps the ended ones for their history.
  const openAccounts = bankAccounts.filter(account => account.is_active !== false);
  const isTenantType = TENANT_TYPES.has(form.payment_type);
  // A deposit belongs to one lease; rent may be booked on the tenant alone.
  const leaseLabel = form.payment_type === "KAUTION" ? "Mietvertrag *" : "Mietvertrag";
  const reserveProperty = bankAccounts.find(account => account.id === form.bank_account_id)?.property_id;
  // An owner payment names the unit it pays (#1124): the units the owner held in the property of the chosen account.
  const ownerPayment = !isTenantType && form.payment_type !== 'RUECKLAGENENTNAHME';
  const heldUnits = unitsHeldBy(form.owner_profile_id, reserveProperty, units, ownership);
  // The payment belongs to the property of its account, so only owners of a unit there are offered.
  const offeredOwners = reserveProperty
    ? ownerProfiles.filter(owner => unitsHeldBy(owner.id, reserveProperty, units, ownership).length > 0)
    : ownerProfiles;
  const unitValue = chosenUnit(form.unit_id, heldUnits);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (form.payment_type === 'RUECKLAGENENTNAHME' && (!form.reserve_cost_entry_id || !form.reserve_register_entry_id)) {
      setFormError('Bitte verknüpfen Sie einen bestätigten Kostenbeleg und einen Beschluss aus der Beschluss-Sammlung.'); return;
    }
    const amounts = amountReader();
    const amount = amounts.required("Betrag", form.amount, { positive: true });
    setAmountError(amounts.refusal?.message ?? null);
    if (amounts.refusal) return;
    setSaving(true);
    try {
      const created = await createPayment({ ...form, amount, unit_id: ownerPayment ? unitValue || null : null });
      setShowForm(false);
      if (created.account_type_warning) {
        setSavedDraft(created);
        // Discard the previous dataset immediately and refresh with the current filters.
        lifecycle.current.generation++;
        setLoaded(null);
        setListRevision(revision => revision + 1);
      } else {
        navigate(`/zahlungen/${created.id}`);
      }
    } catch (err) {
      setFormError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="grid gap-6 [&>*]:!my-0">
      <div className={headerRow}>
        <h1>Zahlungen</h1>
        <button className="btn btn--primary" onClick={openCreate}>
          + Neue Zahlung
        </button>
      </div>

      {notice && <Notice tone="success" confirmation onClose={() => setNotice(null)}>{notice}</Notice>}

      <div className="actions [&>*]:!my-0">
        <button type="button" className="btn" aria-expanded={showSepa} aria-controls="payments-sepa" onClick={() => setShowSepa(value => !value)}>
          {showSepa ? "SEPA-Lastschrift schließen" : "SEPA-Lastschrift öffnen"}
        </button>
        <button type="button" className="btn" disabled={!currentDataset || downloading} onClick={() => void downloadCsv()}>CSV herunterladen</button>
      </div>
      {showSepa && <div id="payments-sepa" className="card"><SepaExport bankAccounts={openAccounts} properties={properties} /></div>}

      {/* Filters */}
      <div className="flex flex-wrap items-end gap-2 [&>*]:!my-0">
        <Select
          aria-label="Statusfilter"
          value={statusFilter}
          onChange={(e) => setFilter("status", e.target.value)}
          className="compact-filter"
        >
          {STATUS_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Bankkontofilter"
          value={accountFilter}
          onChange={(e) => setFilter("bank_account_id", e.target.value)}
          className="compact-filter"
        >
          <option value="">Alle Konten</option>
          {bankAccounts.map((a) => (
            <option key={a.id} value={a.id}>
              {`${getAccountLabel(a.id)}${a.is_active === false ? " (beendet)" : ""}`}
            </option>
          ))}
        </Select>
        <Select
          aria-label="Zahlungstypfilter"
          value={typeFilter}
          onChange={(e) => setFilter("payment_type", e.target.value)}
          className="compact-filter"
        >
          <option value="">Alle Typen</option>
          {PAYMENT_TYPE_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      </div>

      {downloading && <p>CSV wird geladen…</p>}
      {downloadError && <Notice tone="error">{downloadError}</Notice>}
      {currentDataset && <div className="grid gap-2 [&>*]:!my-0">
        <p>Listensaldo: <output aria-label="Listensaldo" className="amount">{formatMoney(payments.reduce((total, payment) => total + (payment.direction === "OUT" ? -centsFromDecimal(payment.amount) : centsFromDecimal(payment.amount)), 0n))}</output></p>
        <p>Eingänge minus Ausgänge aller angezeigten Zeilen, einschließlich Entwürfen, Stornos und aufbewahrter verworfener Zahlungen je Filter. Kein tatsächlicher Kontostand.</p>
      </div>}

      {savedDraft?.account_type_warning && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <Notice tone="success" confirmation onClose={() => setSavedDraft(null)}>
            <p>Zahlung als Entwurf gespeichert.</p>
          </Notice>
          <PaymentAccountWarning code={savedDraft.account_type_warning} />
          <Link className="link underline inline-block" to={`/zahlungen/${savedDraft.id}`}>Entwurf öffnen</Link>
        </div>
      )}

      {showForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neue Zahlung anlegen</h2>
          <form onSubmit={handleSubmit} onChangeCapture={() => setFormError(null)} noValidate={form.payment_type === 'RUECKLAGENENTNAHME'} className={`select-caption-grid form-grid [&>*]:!my-0 ${form.payment_type === 'RUECKLAGENENTNAHME' ? 'reserve-payment-form' : ''}`}>
            {!loading && !error && !openAccounts.length && <div className="form-full-width">
              <Notice tone="info">{bankAccounts.length ? "Kein aktives Bankkonto" : "Kein Bankkonto"} vorhanden. Legen Sie unter <ListBackLink className="link underline" to="/bankkonten">Bankkonten</ListBackLink> ein Konto an.</Notice>
            </div>}
            <label>
              Bankkonto *
              <Select
                aria-label="Bankkonto *"
                required
                value={form.bank_account_id}
                onChange={(e) => {
                  const property = bankAccounts.find(account => account.id === e.target.value)?.property_id;
                  const otherOwner = property && !unitsHeldBy(form.owner_profile_id, property, units, ownership).length;
                  setForm({ ...form, bank_account_id: e.target.value, unit_id: undefined, reserve_cost_entry_id: null, reserve_register_entry_id: null,
                    owner_profile_id: otherOwner ? null : form.owner_profile_id });
                }}
              >
                <option value="">Konto wählen</option>
                {openAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {getAccountLabel(a.id)}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Zahlungstyp *
              <Select
                aria-label="Zahlungstyp *"
                required
                value={form.payment_type}
                onChange={(e) =>
                  setForm({
                    ...form,
                    payment_type: e.target.value,
                    reserve_cost_entry_id: null, reserve_register_entry_id: null, unit_id: undefined,
                    // A withdrawal is always paid out; leaving it goes back to the direction of a new payment.
                    direction: e.target.value === 'RUECKLAGENENTNAHME' ? 'OUT' : form.payment_type === 'RUECKLAGENENTNAHME' ? 'IN' : form.direction,
                    // Clear counterparty when switching between tenant/owner types
                    tenant_profile_id: null,
                    owner_profile_id: null,
                    lease_agreement_id: null,
                  })
                }
              >
                {PAYMENT_TYPE_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Richtung *
              <Select
                aria-label="Richtung *"
                required
                value={form.direction}
                onChange={(e) =>
                  setForm({ ...form, direction: e.target.value as PaymentDirection })
                }
              >
                <option value="IN">Eingang (Einzahlung)</option>
                <option value="OUT">Ausgang (Auszahlung)</option>
              </Select>
            </label>
            <label>
              Betrag *
              <input
                type="text"
                required
                inputMode="decimal"
                placeholder="700,00"
                aria-label="Betrag *"
                value={form.amount}
                aria-invalid={!!amountError}
                aria-describedby={amountError ? "payment-amount-error" : undefined}
                onChange={(e) => {
                  setAmountError(null);
                  setForm({ ...form, amount: e.target.value });
                }}
              />
              {amountError && <span id="payment-amount-error" className="error-text" role="alert">{amountError}</span>}
            </label>
            <label>
              Wertstellungsdatum *
              <DateField
                required
                value={form.value_date}
                onChange={(e) =>
                  setForm({ ...form, value_date: e.target.value })
                }
              />
            </label>
            {form.payment_type === 'RUECKLAGENENTNAHME' ? <p className="form-full-width">Eine Rücklagenentnahme ist eine Auszahlung ohne Mieter- oder Eigentümerzuordnung.</p> : isTenantType ? (
              <label>
                Mieter *
                <Select
                  aria-label="Mieter *"
                  required
                  value={form.tenant_profile_id ?? ""}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      tenant_profile_id: e.target.value || null,
                      owner_profile_id: null,
                    })
                  }
                >
                  <option value="">Mieter wählen</option>
                  {tenantProfiles.map((tp) => <option key={tp.id} value={tp.id}>{getPersonName(tp.person_id)}</option>)}
                </Select>
              </label>
            ) : (
              <div>
                <label>
                  Eigentümer *
                  <Select
                    aria-label="Eigentümer *"
                    required
                    value={form.owner_profile_id ?? ""}
                    onChange={(e) =>
                      setForm({
                        ...form,
                        owner_profile_id: e.target.value || null,
                        tenant_profile_id: null,
                        unit_id: undefined,
                      })
                    }
                  >
                    <option value="">Eigentümer wählen</option>
                    {offeredOwners.map((op) => <option key={op.id} value={op.id}>{getPersonName(op.person_id)}</option>)}
                  </Select>
                </label>
                {reserveProperty && !offeredOwners.length && <p className="empty-hint">Im Objekt dieses Bankkontos ist kein Eigentum erfasst. Tragen Sie es unter „Objekte“ bei der Einheit ein.</p>}
              </div>
            )}
            {ownerPayment && (
              <PaymentUnitSelect units={heldUnits} value={unitValue} onChange={(unit) => setForm({ ...form, unit_id: unit || null })} />
            )}
            {isTenantType && (
              <label>
                {leaseLabel}
                <Select
                  aria-label={leaseLabel}
                  required={form.payment_type === "KAUTION"}
                  value={form.lease_agreement_id ?? ""}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      lease_agreement_id: e.target.value || null,
                    })
                  }
                >
                  <option value="">{form.payment_type === "KAUTION" ? "Mietvertrag wählen" : "(kein)"}</option>
                  {leases.map((l) => {
                    const tp = tenantProfiles.find((t) => t.id === l.tenant_profile_id);
                    return (
                      <option key={l.id} value={l.id}>
                        {tp ? getPersonName(tp.person_id) : "—"} ab {formatDate(l.valid_from)}
                        {l.valid_to ? ` bis ${formatDate(l.valid_to)}` : " (laufend)"}
                      </option>
                    );
                  })}
                </Select>
              </label>
            )}
            <MonthSelect
              label="Periode Monat"
              emptyLabel="Ohne Monat"
              value={form.period_month ?? ""}
              onChange={(e) => setForm({ ...form, period_month: e.target.value ? parseInt(e.target.value, 10) : null })}
            />
            <label>
              Periode Jahr
              <input
                type="number"
                min="2000"
                max="2100"
                step="1"
                value={form.period_year ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    period_year: e.target.value ? parseInt(e.target.value, 10) : null,
                  })
                }
                placeholder="z. B. 2025"
              />
            </label>
            {form.payment_type === 'RUECKLAGENENTNAHME' && <ReserveEvidenceFields propertyId={reserveProperty}
              cost={form.reserve_cost_entry_id || ''} register={form.reserve_register_entry_id || ''}
              onChange={(cost, register) => setForm({ ...form, reserve_cost_entry_id: cost || null, reserve_register_entry_id: register || null })} />}
            <label className="form-full-width">
              Notiz
              <textarea
                value={form.note ?? ""}
                onChange={(e) =>
                  setForm({ ...form, note: e.target.value || null })
                }
                rows={2}
                placeholder="Optionale Bemerkung"
              />
            </label>
            {formError && <div className="form-full-width"><Notice tone="error">{formError}</Notice></div>}
            <div className="form-actions [&>*]:!my-0">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saving}
              >
                {saving ? "Anlegen…" : "Anlegen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setShowForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      <div className="card grid gap-4 [&>*]:!my-0">
        {error ? (
          <ListState loading={false} error={error} retry={reload} empty={null} />
        ) : loading || loaded?.key !== queryKey ? (
          <ListState loading error={null} empty={null} />
        ) : payments.length === 0 ? (
          <ListState loading={false} error={null} empty="Keine Zahlungen vorhanden." flush />
        ) : (
            <DataTable wide="xl">
              <thead>
                <tr>
                  <th>Datum</th>
                  <th>Typ</th>
                  <th>Richtung</th>
                  <th>Gegenpartei</th>
                  <th>Konto</th>
                  <th className="numeric">Betrag</th>
                  <th>Periode</th>
                  <th>Status</th>
                  <th><span className="sr-only">Aktionen</span></th>
                </tr>
              </thead>
              <tbody>
                {payments.map((p) => (
                  <tr
                    key={p.id}
                    style={{
                      opacity: p.reversed_by_id ? 0.55 : 1,
                      textDecoration: p.reversed_by_id ? "line-through" : undefined,
                    }}
                  >
                    <td>{formatDate(p.value_date)}</td>
                    <td>
                      {PAYMENT_TYPE_LABELS[p.payment_type] ?? "—"}
                      {p.reverses_id && (
                        <div className="text-sm text-destructive">
                          Storno
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={keyValue}>
                        {paymentDirectionLabels[p.direction] ?? "—"}
                      </span>
                    </td>
                    <td>
                      <BreakableText>{getCounterpartyName(p)}</BreakableText>
                      {p.unit_id && <div className="text-sm text-muted-foreground"><BreakableText>{`Einheit: ${getUnitNumber(p.unit_id)}`}</BreakableText></div>}
                    </td>
                    <td>
                      <BreakableText>{getAccountLabel(p.bank_account_id)}</BreakableText>
                    </td>
                    <td className="numeric">
                      <span className="amount">{formatMoney(centsFromDecimal(p.amount))}</span>
                    </td>
                    <td>
                      {p.period_year
                        ? formatMonthYear(p.period_month, p.period_year)
                        : "—"}
                    </td>
                    <td>
                      <span className={`badge ${STATUS_CSS[p.status] ?? ""}`}>
                        {paymentStatusLabels[p.status] ?? "—"}
                      </span>
                    </td>
                    <td>
                      <Link
                        to={`/zahlungen/${p.id}`} state={listReturnState}
                        className="btn btn--small"
                      >
                        Details
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </DataTable>
        )}
      </div>
    </div>
  );
}
