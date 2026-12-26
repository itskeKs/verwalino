import { DataTable } from "../components/ui/table";
import "./IntakeJourney.css";
import { ListState } from "../components/ui/list-state";
import { FileName } from "../components/ui/file-name";
import { Notice } from "../components/ui/notice";
import { ShortHash } from "../components/ShortHash";
import { documentLabels, categoryLabel, distributionLabel, apportionabilityLabel } from "../lib/domainLabels";
import { ApportionabilityOptions } from "../components/ApportionabilityOptions";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Cost entry detail page -- view, edit (drafts only), confirm, reject, correct.
 *
 * GoBD: confirmed entries are read-only. Correction = new version (POST correction).
 * Shows version chain when superseded_by_id is set.
 * 422 validation errors on confirm are displayed clearly.
 */

import { ListBackLink } from "../components/ListBackLink";
import { useEffect, useState, useCallback, useRef } from "react";
import { centsFromDecimal, formatDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { amountInputValue, amountReader, type AmountRefusal } from "../lib/germanAmount";
import { useParams, Link, useNavigate } from "react-router-dom";
import {
  getCostEntry,
  updateCostEntry,
  confirmCostEntry,
  rejectCostEntry,
  createCostEntryCorrection,
  listCostCategories,
  listProperties,
  listInvoiceDocuments,
} from "../api/endpoints";
import type {
  CostEntry,
  CostEntryUpdate,
  CostCategory,
  Property,
  InvoiceDocument,
} from "../api/types";
import { ApiError } from "../api/client";
import { SourceBadge } from "../components/SourceBadge";
import {
  DISTRIBUTION_KEY_LABELS,
  fromDbDistributionKey,
  toDbDistributionKey,
  fromDbApportionability,
  toDbApportionability,
} from "../lib/costVocabulary";
import { BreakableText } from "../components/ui/BreakableText";

const STATUS_LABELS: Record<string, string> = {
  draft_extracted: "Entwurf (extrahiert)",
  needs_review: "Prüfung nötig",
  confirmed: "Bestätigt",
  rejected: "Verworfen",
  superseded: "Ersetzt",
};

const STATUS_CSS: Record<string, string> = {
  draft_extracted: "badge--draft",
  needs_review: "badge--review",
  confirmed: "badge--confirmed",
  rejected: "badge--rejected",
  superseded: "badge--superseded",
};

// The four amounts of the edit and correction forms. A form holds what the user types (`1.250,50`, opened from the stored
// decimal); the request carries the API decimal read by the one German parser.
const AMOUNT_FIELDS = [
  ["gross_amount", "Bruttobetrag"], ["vat_amount", "USt-Betrag"], ["vat_rate", "USt-Satz (%)"], ["apportionable_tenant_amount", "Umlagefähiger Betrag (Mieter)"],
] as const;

function amountTexts(item: CostEntry): CostEntryUpdate {
  return {
    gross_amount: amountInputValue(item.gross_amount), vat_amount: amountInputValue(item.vat_amount) || null,
    vat_rate: amountInputValue(item.vat_rate) || null, apportionable_tenant_amount: amountInputValue(item.apportionable_tenant_amount) || null,
  };
}

/** The form as a request: empty amounts stay null, typed ones are decimals; `refusal` names the first one that is no amount. */
function readAmounts(form: CostEntryUpdate): { body: CostEntryUpdate; refusal: AmountRefusal | null } {
  const amounts = amountReader();
  const body = { ...form };
  for (const [field, label] of AMOUNT_FIELDS) body[field] = amounts.optional(label, form[field] ?? "", null);
  return { body, refusal: amounts.refusal };
}

function isEditable(status: string): boolean {
  return status === "draft_extracted" || status === "needs_review";
}

function isConfirmable(status: string): boolean {
  return status === "draft_extracted" || status === "needs_review";
}

/**
 * A correction starts at the end of a chain: at the confirmed item that nothing follows, or at the rejected correction
 * that ends it (a correction of the last confirmed content, which the page has to know to pre-fill the form).
 */
function isCorrectable(entry: CostEntry, counted: CostEntry | null): boolean {
  if (entry.superseded_by_id !== null) return false;
  return entry.status === "confirmed" || (entry.status === "rejected" && counted !== null);
}

export function CostEntryDetailPage() {
  const { entryId } = useParams<{ entryId: string }>();
  const navigate = useNavigate();
  const [entry, setEntry] = useState<CostEntry | null>(null);
  const [categories, setCategories] = useState<CostCategory[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [documents, setDocuments] = useState<InvoiceDocument[]>([]);
  // The item that counts when it is not this one: the confirmed version before an open or rejected correction, or the last confirmed correction after a replaced item.
  const [counted, setCounted] = useState<CostEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // A failed action says so next to the action that failed: under the buttons of the card, or in the form it came from.
  const [actionError, setActionError] = useState<{ place: "actions" | "form"; message: string } | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  // Edit mode
  const [editing, setEditing] = useState(false);
  const [editForm, setEditForm] = useState<CostEntryUpdate>({});

  // Correction mode
  const [correcting, setCorrecting] = useState(false);
  const [correctionForm, setCorrectionForm] = useState<CostEntryUpdate>({});

  // The refusal of an amount of the open form, shown above its buttons and marked at its field.
  const [amountError, setAmountError] = useState<AmountRefusal | null>(null);
  const amountField = (label: string) => ({
    "aria-invalid": amountError?.field === label ? true : undefined,
    "aria-describedby": amountError?.field === label ? "cost-amount-error" : undefined,
  });

  // The counted version is read for the amount the notice names; without it the notice still names and links the version.
  const countedFor = useRef<string | null>(null);
  const loadCounted = useCallback((e: CostEntry) => {
    countedFor.current = e.id;
    setCounted(null);
    if (!e.counted_entry_id || e.counted_entry_id === e.id) return;
    getCostEntry(e.counted_entry_id)
      .then((other) => { if (countedFor.current === e.id) setCounted(other); })
      .catch(() => undefined);
  }, []);

  const reload = useCallback(() => {
    if (!entryId) return;
    setLoading(true);
    setError(null);
    // The route keeps this component mounted across entries: a correction form
    // opened for the previous entry must not stay open over the next one.
    setCorrecting(false);
    setCorrectionForm({});
    Promise.all([
      getCostEntry(entryId),
      listCostCategories(),
      listProperties(),
      listInvoiceDocuments(entryId),
    ])
      .then(([e, c, p, d]) => {
        setEntry(e);
        loadCounted(e);
        setCategories(c);
        setProperties(p);
        setDocuments(d);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => setLoading(false));
  }, [entryId, loadCounted]);

  useEffect(() => {
    reload();
  }, [reload]);

  function getCategoryLabel(id: string): string {
    const cat = categories.find((c) => c.id === id);
    return categoryLabel(cat);
  }

  function getPropertyName(id: string): string {
    const prop = properties.find((p) => p.id === id);
    return prop ? prop.name : id.slice(0, 8);
  }

  function startEdit() {
    if (!entry) return;
    setEditForm({
      ...amountTexts(entry),
      invoice_date: entry.invoice_date,
      service_period_from: entry.service_period_from,
      service_period_to: entry.service_period_to,
      cost_category_id: entry.cost_category_id,
      vendor_id: entry.vendor_id,
      document_number: entry.document_number,
      owner_distribution_key: entry.owner_distribution_key,
      tenant_distribution_key: entry.tenant_distribution_key,
      tenant_apportionable: entry.tenant_apportionable,
    });
    setEditing(true);
    setActionError(null);
    setAmountError(null);
  }

  async function handleEditSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!entryId) return;
    const { body, refusal } = readAmounts(editForm);
    setAmountError(refusal);
    if (refusal) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await updateCostEntry(entryId, body);
      setEntry(updated);
      setEditing(false);
    } catch (err) {
      setActionError({ place: "form", message: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setActionLoading(false);
    }
  }

  async function handleConfirm() {
    if (!entryId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const confirmed = await confirmCostEntry(entryId);
      setEntry(confirmed);
      loadCounted(confirmed);
    } catch (err) {
      setActionError({ place: "actions", message: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setActionLoading(false);
    }
  }

  async function handleReject() {
    if (!entryId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const rejected = await rejectCostEntry(entryId);
      setEntry(rejected);
      loadCounted(rejected);
    } catch (err) {
      setActionError({ place: "actions", message: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setActionLoading(false);
    }
  }

  function startCorrection() {
    if (!entry) return;
    // A rejected correction is corrected from the confirmed content, not from what was rejected.
    const from = entry.status === "rejected" && counted ? counted : entry;
    setCorrectionForm({
      ...amountTexts(from),
      invoice_date: from.invoice_date,
      service_period_from: from.service_period_from,
      service_period_to: from.service_period_to,
      cost_category_id: from.cost_category_id,
      vendor_id: from.vendor_id,
      document_number: from.document_number,
      owner_distribution_key: from.owner_distribution_key,
      tenant_distribution_key: from.tenant_distribution_key,
      tenant_apportionable: from.tenant_apportionable,
    });
    setCorrecting(true);
    setActionError(null);
    setAmountError(null);
  }

  async function handleCorrectionSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!entryId) return;
    const { body, refusal } = readAmounts(correctionForm);
    setAmountError(refusal);
    if (refusal) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const newVersion = await createCostEntryCorrection(entryId, body);
      // Navigate to the new correction version
      navigate(`/kosten/${newVersion.id}`);
    } catch (err) {
      setActionError({ place: "form", message: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setActionLoading(false);
    }
  }

  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!entry) return (
    <div className="p3-page grid gap-6">
      <p><ListBackLink to="/kosten" className="link">&larr; Alle Kostenpositionen</ListBackLink></p>
      <h1>Kostenposition</h1>
      <ListState flush loading={false} error={error ?? "Kostenposition nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  const failed = (place: "actions" | "form") => actionError?.place === place && <Notice tone="error">{actionError.message}</Notice>;
  const editable = isEditable(entry.status);
  const confirmable = isConfirmable(entry.status);
  const correctable = isCorrectable(entry, counted);
  const countsItself = entry.counted_entry_id === entry.id;
  const countedElsewhere = Boolean(entry.counted_entry_id) && !countsItself;
  const countedAmount = counted ? formatMoney(centsFromDecimal(counted.gross_amount)) : null;

  return (
    <div className="p3-page grid gap-6">
      <p>
        <ListBackLink to="/kosten" className="link">
          &larr; Alle Kostenpositionen
        </ListBackLink>
      </p>
      <h1>
        Kostenposition{" "}
        <span
          className={`badge ${STATUS_CSS[entry.status] ?? ""}`}
        >
          {STATUS_LABELS[entry.status] ?? "Unbekannt"}
        </span>
      </h1>

      {/* A failed reload keeps the loaded entry and says so above it. */}
      {error && <ListState flush loading={false} error={error} retry={reload} empty={null} />}

      {/* GoBD notice for confirmed entries */}
      {entry.status === "confirmed" && (
        <Notice tone="warning">
          <strong>GoBD:</strong> Diese Kostenposition ist bestätigt und
          unveränderbar. Änderungen sind nur als Korrekturversion möglich.
        </Notice>
      )}

      {/* Which version of the correction chain counts: the last confirmed one (settlements, exports, reports) */}
      {entry.status === "confirmed" && entry.superseded_by_id && countedElsewhere && (
        <Notice tone="info">
          Diese Position wurde ersetzt. Gezählt wird die bestätigte Version{countedAmount ? ` über ${countedAmount}` : ""}:{" "}
          <Link to={`/kosten/${entry.counted_entry_id}`} className="link underline">
            Zur bestätigten Version
          </Link>
          .
        </Notice>
      )}
      {entry.status === "confirmed" && entry.superseded_by_id && countsItself && (
        <Notice tone="info">
          Diese Version gilt weiterhin und wird in Abrechnungen, Exporten und Berichten gezählt. Die spätere{" "}
          <Link to={`/kosten/${entry.superseded_by_id}`} className="link underline">
            Korrekturversion
          </Link>{" "}
          ist nicht bestätigt.
        </Notice>
      )}
      {entry.status !== "confirmed" && countedElsewhere && (
        <Notice tone="info">
          {entry.status === "rejected"
            ? "Diese Korrektur wurde verworfen und wird nicht gezählt. "
            : "Diese Korrektur ist noch nicht bestätigt und wird nicht gezählt. "}
          Gezählt wird die bestätigte Version{countedAmount ? ` über ${countedAmount}` : ""}:{" "}
          <Link to={`/kosten/${entry.counted_entry_id}`} className="link underline">
            Zur bestätigten Version
          </Link>
          .
          {entry.superseded_by_id && (
            <>
              {" "}Danach wurde eine neue{" "}
              <Link to={`/kosten/${entry.superseded_by_id}`} className="link underline">
                Korrektur
              </Link>{" "}
              erstellt.
            </>
          )}
        </Notice>
      )}

      {/* Detail card (read-only view) */}
      {!editing && !correcting && (
        <>
          <div className="card grid gap-4">
            <h2>Details</h2>
            <DataTable>
              <tbody>
                <tr>
                  <th scope="row">Objekt</th>
                  <td>
                    <Link
                      to={`/objekte/${entry.property_id}`}
                      className="link"
                    >
                      <BreakableText>{getPropertyName(entry.property_id)}</BreakableText>
                    </Link>
                  </td>
                </tr>
                <tr>
                  <th scope="row">Kategorie</th>
                  <td>{getCategoryLabel(entry.cost_category_id)}</td>
                </tr>
                <tr>
                  <th scope="row">Rechnungsdatum</th>
                  <td>{formatDate(entry.invoice_date)}</td>
                </tr>
                <tr>
                  <th scope="row">Leistungszeitraum</th>
                  <td>
                    {formatDate(entry.service_period_from)} bis {formatDate(entry.service_period_to)}
                  </td>
                </tr>
                <tr>
                  <th scope="row">Bruttobetrag</th>
                  <td>
                    {formatMoney(centsFromDecimal(entry.gross_amount))}
                  </td>
                </tr>
                {entry.vat_amount && (
                  <tr>
                    <th scope="row">USt-Betrag</th>
                    <td>
                      {formatMoney(centsFromDecimal(entry.vat_amount))}
                    </td>
                  </tr>
                )}
                {entry.vat_rate && (
                  <tr>
                    <th scope="row">USt-Satz</th>
                    <td>{formatDecimal(entry.vat_rate)} %</td>
                  </tr>
                )}
                {entry.document_number && (
                  <tr>
                    <th scope="row">Belegnummer</th>
                    <td><BreakableText>{entry.document_number}</BreakableText></td>
                  </tr>
                )}
                <tr>
                  <th scope="row">Verteilerschlüssel Eigentümer</th>
                  <td>{distributionLabel(entry.owner_distribution_key)}</td>
                </tr>
                <tr>
                  <th scope="row">Verteilerschlüssel Mieter</th>
                  <td>{distributionLabel(entry.tenant_distribution_key)}</td>
                </tr>
                <tr>
                  <th scope="row">Umlagefähigkeit</th>
                  <td>{apportionabilityLabel(entry.tenant_apportionable)}</td>
                </tr>
                {entry.apportionable_tenant_amount && (
                  <tr>
                    <th scope="row">Umlagefähiger Betrag (Mieter)</th>
                    <td>
                      {formatMoney(centsFromDecimal(entry.apportionable_tenant_amount))}
                    </td>
                  </tr>
                )}
                <tr>
                  <th scope="row">Quelle</th>
                  <td><SourceBadge source={entry.source} /></td>
                </tr>
                {entry.confirmed_at && (
                  <tr>
                    <th scope="row">Bestätigt am</th>
                    <td>{entry.confirmed_at ? formatDateTime(entry.confirmed_at) : "—"}</td>
                  </tr>
                )}
              </tbody>
            </DataTable>
          </div>

          {confirmable && (
            <p className="muted">
              Eine neue Kostenposition zählt erst, wenn Sie sie bestätigen: Abrechnungen, Berichte und der
              DATEV-Export berücksichtigen nur bestätigte Positionen. Nach der Bestätigung ist die Position
              unveränderbar; Änderungen sind dann nur als Korrektur möglich.
            </p>
          )}

          {/* Action buttons */}
          {(editable || confirmable || correctable) && <div className="actions">
            {editable && (
              <button className="btn btn--primary" onClick={startEdit}>
                Bearbeiten
              </button>
            )}
            {confirmable && (
              <button
                className="btn btn--primary"
                onClick={handleConfirm}
                disabled={actionLoading}
              >
                Bestätigen
              </button>
            )}
            {confirmable && (
              <button
                className="btn btn--danger"
                onClick={handleReject}
                disabled={actionLoading}
              >
                Verwerfen
              </button>
            )}
            {correctable && (
              <button className="btn" onClick={startCorrection}>
                {entry.status === "rejected" ? "Neue Korrektur erstellen" : "Korrektur erstellen"}
              </button>
            )}
          </div>}
          {failed("actions")}
        </>
      )}

      {/* Edit form (drafts only) */}
      {editing && (
        <div className="card grid gap-4">
          <h2>Entwurf bearbeiten</h2>
          <form onSubmit={handleEditSubmit} className="select-caption-grid form-grid">
            <label>
              Kategorie
              <Select
                value={editForm.cost_category_id ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    cost_category_id: e.target.value || null,
                  })
                }
              >
                <option value="">-- Kategorie wählen --</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {categoryLabel(c)}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Rechnungsdatum
              <DateField
                value={editForm.invoice_date ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    invoice_date: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Leistungszeitraum von
              <DateField
                value={editForm.service_period_from ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    service_period_from: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Leistungszeitraum bis
              <DateField
                value={editForm.service_period_to ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    service_period_to: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Bruttobetrag
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Bruttobetrag")}
                value={editForm.gross_amount ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    gross_amount: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              USt-Betrag
              <input
                type="text"
                inputMode="decimal"
                {...amountField("USt-Betrag")}
                value={editForm.vat_amount ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    vat_amount: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              USt-Satz (%)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("USt-Satz (%)")}
                value={editForm.vat_rate ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    vat_rate: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Belegnummer
              <input
                type="text"
                value={editForm.document_number ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    document_number: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Verteilerschlüssel Eigentümer
              <Select
                aria-label="Verteilerschlüssel Eigentümer"
                value={fromDbDistributionKey(editForm.owner_distribution_key ?? "")}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    owner_distribution_key: e.target.value ? toDbDistributionKey(e.target.value) : null,
                  })
                }
              >
                {Object.entries(DISTRIBUTION_KEY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Verteilerschlüssel Mieter
              <Select
                aria-label="Verteilerschlüssel Mieter"
                value={fromDbDistributionKey(editForm.tenant_distribution_key ?? "")}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    tenant_distribution_key: e.target.value ? toDbDistributionKey(e.target.value) : null,
                  })
                }
              >
                {Object.entries(DISTRIBUTION_KEY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Umlagefähigkeit
              <Select
                aria-label="Umlagefähigkeit"
                value={fromDbApportionability(editForm.tenant_apportionable ?? "UMLAGEFAEHIG")}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    tenant_apportionable: e.target.value ? toDbApportionability(e.target.value) : null,
                  })
                }
              >
                <ApportionabilityOptions />
              </Select>
            </label>
            <label>
              Umlagefähiger Betrag (Mieter)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Umlagefähiger Betrag (Mieter)")}
                value={editForm.apportionable_tenant_amount ?? ""}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    apportionable_tenant_amount: e.target.value || null,
                  })
                }
              />
            </label>
            {amountError && <p id="cost-amount-error" role="alert" className="error-text form-full-width">{amountError.message}</p>}
            {actionError?.place === "form" && <div className="form-full-width">{failed("form")}</div>}
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={actionLoading}
              >
                {actionLoading ? "Speichern…" : "Speichern"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => { setEditing(false); setAmountError(null); }}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Correction form (confirmed entries only) */}
      {correcting && (
        <div className="card grid gap-4">
          <h2>Korrekturversion erstellen</h2>
          <p className="muted">
            {entry.status === "rejected" && counted
              ? `Die neue Korrektur geht von der bestätigten Version über ${formatMoney(centsFromDecimal(counted.gross_amount))} aus. `
                + "Die verworfene Korrektur und die bestätigte Version bleiben unverändert erhalten (GoBD)."
              : "Die bestehende Kostenposition bleibt unverändert erhalten (GoBD). Es wird eine neue Korrekturversion angelegt."}
          </p>
          <form onSubmit={handleCorrectionSubmit} className="select-caption-grid form-grid">
            <label>
              Kategorie
              <Select
                value={correctionForm.cost_category_id ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    cost_category_id: e.target.value || null,
                  })
                }
              >
                <option value="">-- Kategorie wählen --</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {categoryLabel(c)}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Rechnungsdatum
              <DateField
                value={correctionForm.invoice_date ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    invoice_date: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Leistungszeitraum von
              <DateField
                value={correctionForm.service_period_from ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    service_period_from: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Leistungszeitraum bis
              <DateField
                value={correctionForm.service_period_to ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    service_period_to: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Bruttobetrag
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Bruttobetrag")}
                value={correctionForm.gross_amount ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    gross_amount: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              USt-Betrag
              <input
                type="text"
                inputMode="decimal"
                {...amountField("USt-Betrag")}
                value={correctionForm.vat_amount ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    vat_amount: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              USt-Satz (%)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("USt-Satz (%)")}
                value={correctionForm.vat_rate ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    vat_rate: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Belegnummer
              <input
                type="text"
                value={correctionForm.document_number ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    document_number: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Verteilerschlüssel Eigentümer
              <Select
                aria-label="Verteilerschlüssel Eigentümer"
                value={fromDbDistributionKey(correctionForm.owner_distribution_key ?? "")}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    owner_distribution_key: e.target.value ? toDbDistributionKey(e.target.value) : null,
                  })
                }
              >
                {Object.entries(DISTRIBUTION_KEY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Verteilerschlüssel Mieter
              <Select
                aria-label="Verteilerschlüssel Mieter"
                value={fromDbDistributionKey(correctionForm.tenant_distribution_key ?? "")}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    tenant_distribution_key: e.target.value ? toDbDistributionKey(e.target.value) : null,
                  })
                }
              >
                {Object.entries(DISTRIBUTION_KEY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Umlagefähigkeit
              <Select
                aria-label="Umlagefähigkeit"
                value={fromDbApportionability(correctionForm.tenant_apportionable ?? "UMLAGEFAEHIG")}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    tenant_apportionable: e.target.value ? toDbApportionability(e.target.value) : null,
                  })
                }
              >
                <ApportionabilityOptions />
              </Select>
            </label>
            <label>
              Umlagefähiger Betrag (Mieter)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Umlagefähiger Betrag (Mieter)")}
                value={correctionForm.apportionable_tenant_amount ?? ""}
                onChange={(e) =>
                  setCorrectionForm({
                    ...correctionForm,
                    apportionable_tenant_amount: e.target.value || null,
                  })
                }
              />
            </label>
            {amountError && <p id="cost-amount-error" role="alert" className="error-text form-full-width">{amountError.message}</p>}
            {actionError?.place === "form" && <div className="form-full-width">{failed("form")}</div>}
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={actionLoading}
              >
                {actionLoading ? "Erstellen…" : "Korrektur erstellen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => { setCorrecting(false); setAmountError(null); }}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Linked documents */}
      <div className="card grid gap-4">
        <h2>Verknüpfte Belege</h2>
        <ListState flush loading={false} error={null} retry={reload} empty={documents.length === 0 ? "Keine Belege vorhanden." : null} />
        {documents.length > 0 && (
          <DataTable wide>
            <thead>
              <tr>
                <th>Dateiname</th>
                <th>Version</th>
                <th>Status</th>
                <th>SHA-256</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td data-label="Dateiname"><FileName name={doc.original_filename ?? "—"} /></td>
                  <td data-label="Version">v{doc.version}</td>
                  <td data-label="Status">
                    <span
                      className={`badge ${doc.status === "active" ? "badge--confirmed" : "badge--superseded"}`}
                    >
                      {documentLabels[doc.status] ?? "Unbekannt"}
                    </span>
                  </td>
                  <td data-label="SHA-256">
                    <ShortHash value={doc.content_sha256} />
                  </td>
                  <td>
                    <Link
                      to={`/belege/${doc.id}`}
                      className="btn btn--small"
                    >
                      Ansehen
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
