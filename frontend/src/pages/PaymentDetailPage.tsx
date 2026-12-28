import { headerRow, keyTerm, keyValue } from "../lib/utils";
import { centsFromDecimal, formatDate, formatDateTime, formatMoney, formatMonthYear } from "../lib/format";
import { paymentStatusLabels, paymentDirectionLabels } from "../lib/domainLabels";
import { ListState } from "../components/ui/list-state";
import { useConfirm } from "../components/ui/useConfirm";
import { MonthSelect } from "../components/ui/month-select";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
/**
 * Payment detail page -- view, book (draft->booked), reverse (Storno),
 * delete draft. GoBD-compliant: booked payments are immutable.
 *
 * Storno chain is shown: if reversed, link to the Storno row;
 * if this IS a Storno, link to the original.
 */

import { ListBackLink } from "../components/ListBackLink";
import { useEffect, useState, useCallback } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import {
  getPayment,
  bookPayment,
  reversePayment,
  deletePayment,
  updatePayment,
  listBankAccounts,
  listProperties,
  listLeases,
  listTenantProfiles,
  listOwnerProfiles,
  listPersons,
  listUnits,
  getCostEntry,
  listRegisterEntries,
} from "../api/endpoints";
import type {
  Payment,
  PaymentMutationResult,
  BankAccount,
  Property,
  LeaseRecord,
  TenantProfile,
  OwnerProfile,
  Person,
  Unit,
  CostEntry,
  RegisterEntry,
} from "../api/types";
import { PaymentAccountWarning } from "../components/PaymentAccountWarning";
import { ReserveEvidenceFields } from "../components/ReserveEvidenceFields";
import { ApiError, errorMessage } from "../api/client";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  booked: "badge--confirmed",
  cancelled: "badge--superseded",
};

export function PaymentDetailPage() {
  const confirm = useConfirm();
  const { paymentId } = useParams<{ paymentId: string }>();
  const navigate = useNavigate();

  const [payment, setPayment] = useState<Payment | PaymentMutationResult | null>(null);
  const [bankAccounts, setBankAccounts] = useState<BankAccount[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editPeriodYear, setEditPeriodYear] = useState<number | null>(null);
  const [editPeriodMonth, setEditPeriodMonth] = useState<number | null>(null);
  const [evidence, setEvidence] = useState<{ reserve_cost_entry_id: string | null; reserve_register_entry_id: string | null } | null>(null);
  const [editNote, setEditNote] = useState<string | null>(null);
  const [reserveReceipt, setReserveReceipt] = useState<CostEntry | null>(null);
  const [reserveResolution, setReserveResolution] = useState<RegisterEntry | null>(null);
  const [reserveEvidenceError, setReserveEvidenceError] = useState('');

  const costId = payment?.payment_type === 'RUECKLAGENENTNAHME' ? payment.reserve_cost_entry_id : null;
  const registerId = payment?.payment_type === 'RUECKLAGENENTNAHME' ? payment.reserve_register_entry_id : null;
  const propertyId = payment?.property_id;
  useEffect(() => {
    let active = true;
    setReserveReceipt(null); setReserveResolution(null); setReserveEvidenceError('');
    Promise.all([
      costId ? getCostEntry(costId) : Promise.resolve(null),
      registerId && propertyId ? listRegisterEntries(propertyId).then(rows => rows.find(row => row.id === registerId) ?? null) : Promise.resolve(null),
    ]).then(([cost, resolution]) => {
      if (active) {
        setReserveReceipt(cost); setReserveResolution(resolution);
        if (registerId && !resolution) setReserveEvidenceError('Der verknüpfte Beschluss konnte nicht geladen werden.');
      }
    }).catch(() => { if (active) setReserveEvidenceError('Die verknüpften Rücklagenbelege konnten nicht geladen werden. Bitte laden Sie die Seite erneut.'); });
    return () => { active = false; };
  }, [costId, registerId, propertyId]);

  const reload = useCallback(() => {
    if (!paymentId) return;
    setLoading(true);
    setError(null);
    Promise.all([
      getPayment(paymentId),
      listBankAccounts(),
      listProperties(),
      listLeases(),
      listTenantProfiles(),
      listOwnerProfiles(),
      listPersons(),
      listUnits(),
    ])
      .then(([p, ba, prop, lease, tp, op, per, unitRows]) => {
        setPayment(p);
        setBankAccounts(ba);
        setProperties(prop);
        setLeases(lease);
        setTenantProfiles(tp);
        setOwnerProfiles(op);
        setPersons(per);
        setUnits(unitRows);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => setLoading(false));
  }, [paymentId]);

  useEffect(() => {
    reload();
  }, [reload]);

  function getAccountLabel(id: string): string {
    const a = bankAccounts.find((ba) => ba.id === id);
    if (!a) return "—";
    const prop = properties.find((p) => p.id === a.property_id);
    return `${a.label}${prop ? ` (${prop.name})` : ""}`;
  }

  function getPropertyName(id: string): string {
    const prop = properties.find((p) => p.id === id);
    return prop ? prop.name : "—";
  }

  function getPersonName(personId: string): string {
    const person = persons.find((p) => p.id === personId);
    if (!person) return "—";
    const parts = [person.first_name, person.last_name].filter(Boolean);
    return parts.length > 0 ? parts.join(" ") : "—";
  }

  function getCounterpartyLabel(): string {
    if (!payment) return "—";
    if (payment.tenant_profile_id) {
      const tp = tenantProfiles.find((t) => t.id === payment.tenant_profile_id);
      return tp ? `Mieter: ${getPersonName(tp.person_id)}` : "—";
    }
    if (payment.owner_profile_id) {
      const op = ownerProfiles.find((o) => o.id === payment.owner_profile_id);
      return op ? `Eigentümer: ${getPersonName(op.person_id)}` : "—";
    }
    return "—";
  }

  function getLeaseLabel(): string {
    if (!payment?.lease_agreement_id) return "—";
    const lease = leases.find((l) => l.id === payment.lease_agreement_id);
    if (!lease) return "—";
    const tp = tenantProfiles.find((t) => t.id === lease.tenant_profile_id);
    const person = tp ? persons.find((p) => p.id === tp.person_id) : null;
    const name = person
      ? [person.first_name, person.last_name].filter(Boolean).join(" ")
      : "";
    return `${name} ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : " (laufend)"}`;
  }

  const isDraft = payment?.status === "draft";
  const isBooked = payment?.status === "booked";
  const isReversed = !!payment?.reversed_by_id;
  const isStorno = !!payment?.reverses_id;
  const canReleaseImport = isDraft && payment?.bank_transaction_id && payment.payment_type === 'RUECKLAGENENTNAHME'
    && !payment.booked_at && !payment.booked_by && !(payment.reserve_cost_entry_id && payment.reserve_register_entry_id);

  // --- Actions ---

  async function handleBook() {
    if (!paymentId) return;
    const confirmed = await confirm({
      title: "Zahlung buchen?",
      action: "Buchen",
      description: "Nach der Buchung ist die Zahlung unveränderbar (GoBD). " +
        "Korrekturen sind nur als Stornobuchung möglich.",
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await bookPayment(paymentId);
      setPayment(updated);
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function handleReverse() {
    if (!paymentId) return;
    const confirmed = await confirm({
      title: "Stornobuchung erstellen?",
      action: "Stornieren",
      description: "Es wird eine Gegenbuchung erzeugt, " +
        "die den Betrag neutralisiert. Die Originalbuchung bleibt erhalten (GoBD).",
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const storno = await reversePayment(paymentId);
      // Navigate to the new Storno payment
      navigate(`/zahlungen/${storno.id}`);
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDelete() {
    if (!paymentId) return;
    const action = canReleaseImport ? "Zuordnung lösen" : "Entwurf verwerfen";
    const confirmed = await confirm({
      title: `${action}?`, action, destructive: true,
      description: canReleaseImport
        ? 'Der Zahlungsentwurf wird verworfen und der Bankumsatz erhält den Status „Neu“. Sie können ihn anschließend neu zuordnen oder ignorieren.'
        : "Die Zahlung kann danach nicht mehr gebucht werden.",
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      await deletePayment(paymentId);
      navigate(canReleaseImport ? `/bankkonten/${payment!.bank_account_id}/umsaetze` : "/zahlungen");
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function handleSaveEdit() {
    if (!paymentId) return;
    if (editPeriodYear === null && editPeriodMonth === null && editNote === null && evidence === null) {
      setIsEditing(false);
      return;
    }
    const selected = evidence || payment;
    if (payment?.payment_type === 'RUECKLAGENENTNAHME' && (!selected?.reserve_cost_entry_id || !selected.reserve_register_entry_id)) {
      setActionError('Bitte verknüpfen Sie einen bestätigten Kostenbeleg und einen Beschluss aus der Beschluss-Sammlung.'); return;
    }
    setActionLoading(true);
    setActionError(null);
    try {
      const updates: Pick<Parameters<typeof updatePayment>[1], "period_year" | "period_month" | "note" | "reserve_cost_entry_id" | "reserve_register_entry_id"> = {};
      if (editPeriodYear !== null) updates.period_year = editPeriodYear;
      if (editPeriodMonth !== null) updates.period_month = editPeriodMonth;
      if (editNote !== null) updates.note = editNote;
      if (evidence) Object.assign(updates, evidence);
      const updated = await updatePayment(paymentId, updates);
      setPayment(updated);
      setIsEditing(false);
      setEvidence(null);
      setEditPeriodYear(null);
      setEditPeriodMonth(null);
      setEditNote(null);
      // Reload to refresh lookups
      await reload();
    } catch (err) {
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  function handleCancelEdit() {
    setIsEditing(false);
    setEvidence(null);
    setEditPeriodYear(null);
    setEditPeriodMonth(null);
    setEditNote(null);
  }

  function handleStartEdit() {
    setEvidence(null);
    setEditPeriodYear(payment?.period_year ?? null);
    setEditPeriodMonth(payment?.period_month ?? null);
    setEditNote(payment?.note ?? null);
    setIsEditing(true);
  }

  // --- Render ---

  if (loading) return <ListState loading error={null} empty={null} />;
  if (!payment) return (
    <div className="grid gap-6 [&>*]:!my-0">
      <p><ListBackLink to="/zahlungen" className="link underline">&larr; Alle Zahlungen</ListBackLink></p>
      <h1>Zahlung</h1>
      <ListState loading={false} error={error ?? "Zahlung nicht gefunden."} retry={reload} empty={null} />
    </div>
  );
  const accountTypeWarning = "account_type_warning" in payment ? payment.account_type_warning : null;

  return (
    <div className="grid gap-6 [&>*]:!my-0">
      <p>
        <ListBackLink to="/zahlungen" className="link underline">
          &larr; Alle Zahlungen
        </ListBackLink>
      </p>

      <div className={headerRow}>
        {/* The row's gap keeps the badges apart; the spaces keep the words apart in the name of the heading. */}
        <h1 className="flex flex-wrap items-center gap-2">
          Zahlung{" "}
          <span
            className={`badge ${STATUS_CSS[payment.status] ?? ""}`}
          >
            {paymentStatusLabels[payment.status] ?? "—"}
          </span>
          {isStorno && <>{" "}<span className="badge badge--rejected">Storno</span></>}
          {isReversed && <>{" "}<span className="badge badge--superseded">Storniert</span></>}
        </h1>
      </div>

      {accountTypeWarning && (
        <div role="status" className="grid gap-2">
          <PaymentAccountWarning code={accountTypeWarning} />
        </div>
      )}

      {actionError && (
        <Notice tone="error">
          <strong>Fehler:</strong> {actionError}
        </Notice>
      )}

      {/* GoBD notice for booked payments */}
      {isBooked && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Diese Zahlung ist gebucht und unveränderbar.
          Korrekturen sind nur als Stornobuchung (Gegenbuchung) möglich.
          {payment.retention_until && (
            <div className="text-sm">
              Aufbewahrung bis: {formatDate(payment.retention_until)}
            </div>
          )}
        </Notice>
      )}

      {/* Storno chain */}
      {isReversed && payment.reversed_by_id && (
        <Notice tone="info">
          Diese Zahlung wurde storniert.{" "}
          <Link
            to={`/zahlungen/${payment.reversed_by_id}`}
            className="link underline"
          >
            Stornobuchung anzeigen
          </Link>
        </Notice>
      )}

      {isStorno && payment.reverses_id && (
        <Notice tone="info">
          Dies ist eine Stornobuchung (Gegenbuchung).{" "}
          <Link to={`/zahlungen/${payment.reverses_id}`} className="link underline">
            Originalbuchung anzeigen
          </Link>
        </Notice>
      )}

      {/* Detail card */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Details</h2>
        <DataTable>
          <tbody>
            <tr>
              <th scope="row"><span className={keyTerm}>Zahlungstyp</span></th>
              <td>
                {PAYMENT_TYPE_LABELS[payment.payment_type] ?? "—"}
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Richtung</span></th>
              <td>
                <span
                  className={keyValue}
                >
                  {paymentDirectionLabels[payment.direction] ?? "—"}
                </span>
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Betrag</span></th>
              <td>
                <span className="amount">{formatMoney(centsFromDecimal(payment.amount))}</span>
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Wertstellung</span></th>
              <td>{formatDate(payment.value_date)}</td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Bankkonto</span></th>
              <td><BreakableText>{getAccountLabel(payment.bank_account_id)}</BreakableText></td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Objekt</span></th>
              <td>
                <Link
                  to={`/objekte/${payment.property_id}`}
                  className="link underline"
                >
                  <BreakableText>{getPropertyName(payment.property_id)}</BreakableText>
                </Link>
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Gegenpartei</span></th>
              <td>
                <BreakableText>{getCounterpartyLabel()}</BreakableText>
                {payment.unit_id && <div><BreakableText>{`Einheit: ${units.find((unit) => unit.id === payment.unit_id)?.number ?? "—"}`}</BreakableText></div>}
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Mietvertrag</span></th>
              <td><BreakableText>{getLeaseLabel()}</BreakableText></td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Periode</span></th>
              <td>
                {payment.period_year
                  ? formatMonthYear(payment.period_month, payment.period_year)
                  : "—"}
              </td>
            </tr>
            <tr>
              <th scope="row"><span className={keyTerm}>Status</span></th>
              <td>
                <span className={`badge ${STATUS_CSS[payment.status] ?? ""}`}>
                  {paymentStatusLabels[payment.status] ?? "—"}
                </span>
              </td>
            </tr>
            {payment.booked_at && (
              <tr>
                <th scope="row"><span className={keyTerm}>Gebucht am</span></th>
                <td>{payment.booked_at ? formatDateTime(payment.booked_at) : "—"}</td>
              </tr>
            )}
            {payment.note && (
              <tr>
                <th scope="row"><span className={keyTerm}>Notiz</span></th>
                <td><BreakableText>{payment.note}</BreakableText></td>
              </tr>
            )}
            {costId && <tr>
              <th scope="row"><span className={keyTerm}>Kostenbeleg</span></th>
              <td><Link className="link underline" to={`/kosten/${costId}`}><BreakableText>{reserveReceipt?.document_number || 'Kostenbeleg öffnen'}</BreakableText></Link></td>
            </tr>}
            {registerId && <tr>
              <th scope="row"><span className={keyTerm}>Beschluss</span></th>
              <td><Link className="link underline" to={`/beschluss-sammlung?property_id=${payment.property_id}#beschluss-${registerId}`}>
                <BreakableText>{reserveResolution ? `Beschluss Nr. ${reserveResolution.sequence_number} · ${reserveResolution.wording}` : 'Beschluss öffnen'}</BreakableText>
              </Link></td>
            </tr>}
          </tbody>
        </DataTable>
        {reserveEvidenceError && <Notice tone="error">{reserveEvidenceError}</Notice>}
      </div>

      {isDraft && payment.payment_type === 'RUECKLAGENENTNAHME' && !isEditing && (!payment.reserve_cost_entry_id || !payment.reserve_register_entry_id) &&
        <Notice tone="error">Diese Rücklagenentnahme bleibt ein Entwurf. Bitte ergänzen Sie über „Bearbeiten“ den bestätigten Kostenbeleg und den Beschluss vor dem Buchen.</Notice>}

      {/* Action buttons */}
      <div className="actions [&>*]:!my-0">
        {isDraft && (
          <>
            {isEditing ? (
              <div className="form-grid select-caption-grid w-full [&>*]:!my-0">
                {/* The update ignores a blank month, so a month that is set cannot be cleared here: it offers no empty choice. */}
                <MonthSelect
                  label="Monat"
                  emptyLabel={payment.period_month == null ? "Ohne Monat" : undefined}
                  value={editPeriodMonth ?? ""}
                  onChange={(e) => setEditPeriodMonth(e.target.value ? parseInt(e.target.value, 10) : null)}
                />
                <label>
                  Jahr
                  <input
                    type="number"
                    min="2000"
                    max="2100"
                    step="1"
                    value={editPeriodYear ?? ""}
                    onChange={(e) => setEditPeriodYear(e.target.value ? parseInt(e.target.value, 10) : null)}
                  />
                </label>
                <label>
                  Notiz
                  <input
                    type="text"
                    value={editNote ?? ""}
                    onChange={(e) => setEditNote(e.target.value || null)}
                  />
                </label>
                {payment.payment_type === 'RUECKLAGENENTNAHME' && <div className="form-grid form-full-width">
                  <ReserveEvidenceFields propertyId={payment.property_id} cost={(evidence || payment).reserve_cost_entry_id || ''}
                    register={(evidence || payment).reserve_register_entry_id || ''}
                    onChange={(cost, register) => setEvidence({ reserve_cost_entry_id: cost || null, reserve_register_entry_id: register || null })} />
                </div>}
                <div className="actions form-full-width [&>*]:!my-0">
                <button
                  className="btn btn--primary"
                  onClick={handleSaveEdit}
                  disabled={actionLoading}
                >
                  {actionLoading ? "Speichern…" : "Speichern"}
                </button>
                <button
                  className="btn"
                  onClick={handleCancelEdit}
                  disabled={actionLoading}
                >
                  Abbrechen
                </button>
                </div>
              </div>
            ) : (
              <>
                <button
                  className="btn btn--primary"
                  onClick={handleBook}
                  disabled={actionLoading}
                >
                  {actionLoading ? "Buchen…" : "Buchen"}
                </button>
                <button
                  className="btn"
                  onClick={handleStartEdit}
                  disabled={actionLoading}
                >
                  Bearbeiten
                </button>
                {!payment.bank_transaction_id && <button
                  className="btn btn--danger"
                  onClick={handleDelete}
                  disabled={actionLoading}
                >
                  Entwurf verwerfen
                </button>}
                {canReleaseImport && <button className="btn" onClick={handleDelete} disabled={actionLoading}>
                  Zuordnung lösen
                </button>}
              </>
            )}
          </>
        )}
        {isBooked && !isReversed && !isStorno && (
          <button
            className="btn btn--danger"
            onClick={handleReverse}
            disabled={actionLoading}
          >
            {actionLoading ? "Stornieren…" : "Stornieren (Gegenbuchung)"}
          </button>
        )}
      </div>
    </div>
  );
}
