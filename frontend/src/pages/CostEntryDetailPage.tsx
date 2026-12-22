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
import { centsFromDecimal, formatDate, formatDateTime, formatMoney } from "../lib/format";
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
  APPORTIONABILITY_LABELS,
  fromDbDistributionKey,
  toDbDistributionKey,
  fromDbApportionability,
  toDbApportionability,
} from "../lib/costVocabulary";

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
  ["gross_amount", "Bruttobetrag"], ["vat_amount", "USt-Betrag"], ["vat_rate", "USt-Satz (%)"], ["apportionable_tenant_amount", "Umlagef. Betrag (Mieter)"],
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

// The notices about the correction chain (a card of the page's superseded colours).
const chainNoticeStyle = { marginBottom: "1rem", background: "#f3e5f5", borderColor: "#ce93d8" } as const;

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
  const [actionError, setActionError] = useState<string | null>(null);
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
          setError(String(err));
        }
      })
      .finally(() => setLoading(false));
  }, [entryId, loadCounted]);

  useEffect(() => {
    reload();
  }, [reload]);

  function getCategoryLabel(id: string): string {
    const cat = categories.find((c) => c.id === id);
    return cat ? `${cat.code} ${cat.label}` : id.slice(0, 8);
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
      setActionError(err instanceof ApiError ? err.message : String(err));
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
      setActionError(err instanceof ApiError ? err.message : String(err));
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
      setActionError(err instanceof ApiError ? err.message : String(err));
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
      setActionError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setActionLoading(false);
    }
  }

  if (loading) return <p>Lade…</p>;
  if (error && !entry) return <p className="error-text">{error}</p>;
  if (!entry) return <p className="error-text">Kostenposition nicht gefunden.</p>;

  const editable = isEditable(entry.status);
  const confirmable = isConfirmable(entry.status);
  const correctable = isCorrectable(entry, counted);
  const countsItself = entry.counted_entry_id === entry.id;
  const countedElsewhere = Boolean(entry.counted_entry_id) && !countsItself;
  const countedAmount = counted ? formatMoney(centsFromDecimal(counted.gross_amount)) : null;

  return (
    <div>
      <p style={{ marginBottom: "0.5rem" }}>
        <ListBackLink to="/kosten" className="link">
          &larr; Alle Kostenpositionen
        </ListBackLink>
      </p>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: "1rem",
          flexWrap: "wrap",
          gap: "0.5rem",
        }}
      >
        <h1 style={{ margin: 0 }}>
          Kostenposition{" "}
          <span
            className={`badge ${STATUS_CSS[entry.status] ?? ""}`}
            style={{ fontSize: "0.8rem", verticalAlign: "middle" }}
          >
            {STATUS_LABELS[entry.status] ?? entry.status}
          </span>
        </h1>
      </div>

      {error && <p className="error-text">{error}</p>}
      {actionError && <p className="error-text">{actionError}</p>}

      {/* GoBD notice for confirmed entries */}
      {entry.status === "confirmed" && (
        <div
          className="card"
          style={{
            marginBottom: "1rem",
            background: "#fff8e1",
            borderColor: "#ffcc02",
          }}
        >
          <strong>GoBD:</strong> Diese Kostenposition ist bestätigt und
          unveränderbar. Änderungen sind nur als Korrekturversion möglich.
        </div>
      )}

      {/* Which version of the correction chain counts: the last confirmed one (settlements, exports, reports) */}
      {entry.status === "confirmed" && entry.superseded_by_id && countedElsewhere && (
        <div className="card" style={chainNoticeStyle}>
          Diese Position wurde ersetzt. Gezählt wird die bestätigte Version{countedAmount ? ` über ${countedAmount}` : ""}:{" "}
          <Link to={`/kosten/${entry.counted_entry_id}`} className="link">
            Zur bestätigten Version
          </Link>
          .
        </div>
      )}
      {entry.status === "confirmed" && entry.superseded_by_id && countsItself && (
        <div className="card" style={chainNoticeStyle}>
          Diese Version gilt weiterhin und wird in Abrechnungen, Exporten und Berichten gezählt. Die spätere{" "}
          <Link to={`/kosten/${entry.superseded_by_id}`} className="link">
            Korrekturversion
          </Link>{" "}
          ist nicht bestätigt.
        </div>
      )}
      {entry.status !== "confirmed" && countedElsewhere && (
        <div className="card" style={chainNoticeStyle}>
          {entry.status === "rejected"
            ? "Diese Korrektur wurde verworfen und wird nicht gezählt. "
            : "Diese Korrektur ist noch nicht bestätigt und wird nicht gezählt. "}
          Gezählt wird die bestätigte Version{countedAmount ? ` über ${countedAmount}` : ""}:{" "}
          <Link to={`/kosten/${entry.counted_entry_id}`} className="link">
            Zur bestätigten Version
          </Link>
          .
          {entry.superseded_by_id && (
            <>
              {" "}Danach wurde eine neue{" "}
              <Link to={`/kosten/${entry.superseded_by_id}`} className="link">
                Korrektur
              </Link>{" "}
              erstellt.
            </>
          )}
        </div>
      )}

      {/* Detail card (read-only view) */}
      {!editing && !correcting && (
        <>
          <div className="card" style={{ marginBottom: "1.5rem" }}>
            <h2>Details</h2>
            <table className="info-table">
              <tbody>
                <tr>
                  <td>Objekt</td>
                  <td>
                    <Link
                      to={`/objekte/${entry.property_id}`}
                      className="link"
                    >
                      {getPropertyName(entry.property_id)}
                    </Link>
                  </td>
                </tr>
                <tr>
                  <td>Kategorie</td>
                  <td>{getCategoryLabel(entry.cost_category_id)}</td>
                </tr>
                <tr>
                  <td>Rechnungsdatum</td>
                  <td>{formatDate(entry.invoice_date)}</td>
                </tr>
                <tr>
                  <td>Leistungszeitraum</td>
                  <td>
                    {formatDate(entry.service_period_from)} bis {formatDate(entry.service_period_to)}
                  </td>
                </tr>
                <tr>
                  <td>Bruttobetrag</td>
                  <td style={{ fontFamily: "var(--mono)" }}>
                    {formatMoney(centsFromDecimal(entry.gross_amount))}
                  </td>
                </tr>
                {entry.vat_amount && (
                  <tr>
                    <td>USt-Betrag</td>
                    <td style={{ fontFamily: "var(--mono)" }}>
                      {formatMoney(centsFromDecimal(entry.vat_amount))}
                    </td>
                  </tr>
                )}
                {entry.vat_rate && (
                  <tr>
                    <td>USt-Satz</td>
                    <td>{entry.vat_rate}%</td>
                  </tr>
                )}
                {entry.document_number && (
                  <tr>
                    <td>Belegnummer</td>
                    <td>{entry.document_number}</td>
                  </tr>
                )}
                <tr>
                  <td>Verteilerschl. Eigentümer</td>
                  <td>{entry.owner_distribution_key ?? "—"}</td>
                </tr>
                <tr>
                  <td>Verteilerschl. Mieter</td>
                  <td>{entry.tenant_distribution_key ?? "—"}</td>
                </tr>
                <tr>
                  <td>Umlagefähigkeit</td>
                  <td>{entry.tenant_apportionable}</td>
                </tr>
                {entry.apportionable_tenant_amount && (
                  <tr>
                    <td>Umlagef. Betrag</td>
                    <td style={{ fontFamily: "var(--mono)" }}>
                      {formatMoney(centsFromDecimal(entry.apportionable_tenant_amount))}
                    </td>
                  </tr>
                )}
                <tr>
                  <td>Quelle</td>
                  <td><SourceBadge source={entry.source} /></td>
                </tr>
                {entry.confirmed_at && (
                  <tr>
                    <td>Bestätigt am</td>
                    <td>{entry.confirmed_at ? formatDateTime(entry.confirmed_at) : "—"}</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          {confirmable && (
            <p className="muted">
              Eine neue Kostenposition zählt erst, wenn Sie sie bestätigen: Abrechnungen, Berichte und der
              DATEV-Export berücksichtigen nur bestätigte Positionen. Nach der Bestätigung ist die Position
              unveränderbar; Änderungen sind dann nur als Korrektur möglich.
            </p>
          )}

          {/* Action buttons */}
          <div
            style={{
              display: "flex",
              gap: "0.5rem",
              marginBottom: "1.5rem",
              flexWrap: "wrap",
            }}
          >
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
                className="btn"
                onClick={handleReject}
                disabled={actionLoading}
                style={{ borderColor: "#b71c1c", color: "#b71c1c" }}
              >
                Verwerfen
              </button>
            )}
            {correctable && (
              <button className="btn" onClick={startCorrection}>
                {entry.status === "rejected" ? "Neue Korrektur erstellen" : "Korrektur erstellen"}
              </button>
            )}
          </div>
        </>
      )}

      {/* Edit form (drafts only) */}
      {editing && (
        <div className="card" style={{ marginBottom: "1.5rem" }}>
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
                    {c.code} {c.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Rechnungsdatum
              <input
                type="date"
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
              <input
                type="date"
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
              <input
                type="date"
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
              Verteilerschl. Eigentümer
              <Select
                aria-label="Verteilerschl. Eigentümer"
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
              Verteilerschl. Mieter
              <Select
                aria-label="Verteilerschl. Mieter"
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
                {Object.entries(APPORTIONABILITY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Umlagef. Betrag (Mieter)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Umlagef. Betrag (Mieter)")}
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
        <div className="card" style={{ marginBottom: "1.5rem" }}>
          <h2>Korrekturversion erstellen</h2>
          <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", marginBottom: "0.75rem" }}>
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
                    {c.code} {c.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Rechnungsdatum
              <input
                type="date"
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
              <input
                type="date"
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
              <input
                type="date"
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
              Verteilerschl. Eigentümer
              <Select
                aria-label="Verteilerschl. Eigentümer"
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
              Verteilerschl. Mieter
              <Select
                aria-label="Verteilerschl. Mieter"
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
                {Object.entries(APPORTIONABILITY_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Umlagef. Betrag (Mieter)
              <input
                type="text"
                inputMode="decimal"
                {...amountField("Umlagef. Betrag (Mieter)")}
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
      <div className="card">
        <h2>Verknüpfte Belege</h2>
        {documents.length === 0 ? (
          <p className="empty-hint">Keine Belege verknüpft.</p>
        ) : (
          <table className="data-table">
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
                  <td>{doc.original_filename ?? "—"}</td>
                  <td>v{doc.version}</td>
                  <td>
                    <span
                      className={`badge ${doc.status === "active" ? "badge--confirmed" : "badge--superseded"}`}
                    >
                      {doc.status}
                    </span>
                  </td>
                  <td>
                    <code title={doc.content_sha256}>
                      {doc.content_sha256.slice(0, 12)}…
                    </code>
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
          </table>
        )}
      </div>
    </div>
  );
}
