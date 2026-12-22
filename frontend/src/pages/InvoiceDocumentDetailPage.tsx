import { Select } from "../components/ui/select";
/**
 * Invoice document detail page -- view, verify integrity, extraction review,
 * create cost entry from extraction, new version upload.
 *
 * M2 GoBD: no delete. Released documents are immutable.
 * Extraction payload is shown with per-field confidence.
 * From here the user can pre-fill a cost_entry draft.
 */

import { useEffect, useState, useCallback, useRef } from "react";
import { useParams, Link, useNavigate } from "react-router-dom";
import {
  getInvoiceDocument,
  retryInvoiceExtraction,
  verifyInvoiceDocument,
  createInvoiceDocumentVersion,
  invoiceDocumentContentUrl,
  createCostEntry,
  getCostEntry,
  listInvoiceDocuments,
  listCostCategories,
  listProperties,
} from "../api/endpoints";
import type {
  ExtractionPayload,
  InvoiceDocument,
  VerifyResult,
  CostCategory,
  CostEntry,
  Property,
  CostEntryCreate,
} from "../api/types";
import { ApiError } from "../api/client";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { InvoiceModelUsage } from "../components/InvoiceModelUsage";
import { InvoiceProcessingExplanation, InvoiceProcessingStatus } from "../components/InvoiceProcessingStatus";
import { INVOICE_RETRY_FAILED, INVOICE_RETRY_REFUSED } from "../lib/invoiceProcessing";
import { Badge } from "../components/ui/badge";
import { formatDate, formatDateTime, formatDecimalMoney, formatIban, formatPercent, shown } from "../lib/format";
import { amountInputValue, amountReader } from "../lib/germanAmount";

/** Human-readable short label for source_format values from the e-invoice parser. */
const FORMAT_LABELS: Record<string, string> = {
  XRECHNUNG_UBL: "XRechnung",
  XRECHNUNG_CII: "XRechnung",
  ZUGFERD: "ZUGFeRD",
};

/** A proposal of an attempt, or fields a person or an earlier release stored; the stub every upload starts with is neither. */
function hasProposal(ext: ExtractionPayload): boolean {
  return Boolean(ext.attempt_id) || ext.is_einvoice === true || [ext.vendor_name, ext.invoice_date, ext.document_number, ext.gross_amount,
    ext.vat_amount, ext.vat_rate, ext.service_period_from, ext.service_period_to, ext.suggested_category_code, ext.vendor_iban].some(value => value != null);
}

function confidenceColor(c: number): string {
  if (c >= 0.8) return "#2e7d32";
  if (c >= 0.5) return "#e65100";
  return "#b71c1c";
}

function confidenceLabel(c: number): string {
  if (c >= 0.8) return "Hoch";
  if (c >= 0.5) return "Mittel";
  if (c > 0) return "Niedrig";
  return "—";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** The cost item and its corrections in order: a confirmed item points at its correction (`superseded_by_id`), each item is read once. */
async function readCorrectionChain(costId: string): Promise<CostEntry[]> {
  const items: CostEntry[] = [];
  for (let next: string | null = costId; next && !items.some((item) => item.id === next); next = items[items.length - 1].superseded_by_id) {
    items.push(await getCostEntry(next));
  }
  return items;
}

/** A read of the page: until it is answered it is `pending`, and a `failed` one is no answer either; the card never takes either for one. */
type Read<T> = { state: "pending" } | { state: "failed" } | { state: "done"; value: T };
const PENDING: Read<never> = { state: "pending" };

/** A cost item that is neither confirmed nor rejected: the only kind a receipt version can be attached to. */
const isOpenItem = (item: CostEntry) => !["confirmed", "rejected"].includes(item.status);

/** The cost items whose receipts decide the card: where the current version of a replaced one may hang, or the open correction at the end of the chain. */
function receiptCostIds(doc: Pick<InvoiceDocument, "status">, chain: CostEntry[] | null): string[] {
  if (doc.status === "superseded") return chain ? chain.map((item) => item.id) : [];
  const end = chain?.[chain.length - 1];
  return chain && chain.length > 1 && end && isOpenItem(end) ? [end.id] : [];
}

type Card = {
  form: boolean;
  target: string | null;
  hint: { text: string; link?: { to: string; label: string } | null; role?: "status" | "alert" } | null;
};

/**
 * What the card „Neue Version hochladen“ says and where the upload goes: the one place that decides it, and it decides as the API
 * does (`InvoiceDocumentService.create_new_version`). The API starts at the cost item the receipt hangs on (`chain[0]`, the receipt's
 * own item), follows `superseded_by_id` to the END of the chain (`_correction_end`) and answers by the end alone, whatever the first
 * item is (the one table; "taken": another active receipt hangs on the end):
 *
 *   end confirmed                          409 `cost_correction_required`: a correction of the end is needed first
 *   end rejected                           409 `cost_correction_rejected`: a new correction is needed first, if one can be made
 *                                          (`CostEntryService._correction_anchor`: the chain has a confirmed item, `counted_entry_id`)
 *   end open, the receipt's own item       accepted, no target
 *   end open, a correction, not taken      accepted with the end as target (any other target: 409 `receipt_destination_mismatch`)
 *   end open, a correction, taken          409 `cost_has_active_source`
 *
 * The first item only decides what the card may say about it (the intro and the version that stays): it is the receipt's own
 * item, and „bestätigt und unveränderbar“ is true of it only when it is confirmed. `form` is false where no upload can succeed
 * and while the state is not known; `target` is the open correction the upload carries (null: no target). `chain` is the read of
 * the cost item and its corrections (null: the receipt has no cost item), `receipts` the read of the receipts on the items of
 * `receiptCostIds` (null: none is needed). A read that is pending or failed establishes nothing: no sentence of a state, and an
 * upload the API decides on and explains when it refuses.
 */
function versionCard(doc: InvoiceDocument, chain: Read<CostEntry[]> | null, receipts: Read<InvoiceDocument[]> | null): Card {
  const plain: Card = { form: true, target: null, hint: null };
  const loading: Card = { form: false, target: null, hint: { text: "Lade…", role: "status" } };
  const unreadable = (target: string | null): Card => ({ form: true, target, hint: {
    text: "Der Stand der Kostenposition dieses Belegs konnte nicht geladen werden. Bitte die Seite neu laden. Beim Hochladen prüft das System, ob und wo die neue Version angehängt werden kann, und nennt andernfalls den Grund.",
    role: "alert",
  } });
  if (doc.status === "superseded") {
    const current = receipts?.state === "done" ? receipts.value.find((receipt) => receipt.status === "active" && receipt.chain_root_id === doc.chain_root_id) : undefined;
    return { form: false, target: null, hint: {
      text: "Diese Version des Belegs wurde ersetzt. Eine neue Version lässt sich nur an die aktuelle Version des Belegs hochladen. ",
      link: current ? { to: `/belege/${current.id}`, label: "Zur aktuellen Version" } : null,
    } };
  }
  if (!chain) return plain;
  if (chain.state === "pending") return loading;
  if (chain.state === "failed") return unreadable(null);
  const [own] = chain.value;
  const end = chain.value[chain.value.length - 1];
  if (!own || !end) return unreadable(null);
  // The end is a correction of the receipt's cost item, or that item itself (a chain of one).
  const correction = chain.value.length > 1;
  const single = chain.value.length === 2;
  const toEnd = `/kosten/${end.id}`;
  if (end.status === "confirmed") {
    return { form: false, target: null, hint: correction
      ? { text: "Die letzte Korrektur der Kostenposition dieses Belegs ist bestätigt und unveränderbar (GoBD). Zuerst muss für diese Korrektur eine weitere Korrektur erstellt werden; danach lässt sich hier die neue Version des Belegs hochladen. ", link: { to: toEnd, label: "Weitere Korrektur der Kostenposition erstellen" } }
      : { text: "Die Kostenposition dieses Belegs ist bestätigt und unveränderbar (GoBD). Zuerst muss für die Kostenposition eine Korrektur erstellt werden; danach lässt sich hier die neue Version des Belegs hochladen. ", link: { to: toEnd, label: "Korrektur der Kostenposition erstellen" } } };
  }
  if (end.status === "rejected") {
    // A rejected end can be corrected again only from a confirmed item before it, in the chain read or before it (`counted_entry_id`: `_correction_anchor`);
    // a chain without one counts nowhere and takes no correction: the receipt has to be uploaded anew.
    if (!end.counted_entry_id && !chain.value.some((item) => item.status === "confirmed")) {
      return { form: false, target: null, hint: {
        text: "Die Kostenposition dieses Belegs wurde verworfen und wird nicht gezählt. Eine neue Version des Belegs lässt sich daran nicht anhängen. Wird der Beleg noch gebraucht, muss er unter „Belege“ erneut hochgeladen und aus dem neuen Beleg eine neue Kostenposition erstellt werden. ",
        link: { to: "/belege", label: "Zu den Belegen" },
      } };
    }
    return { form: false, target: null, hint: {
      text: `${correction ? "Die letzte Korrektur der Kostenposition dieses Belegs wurde verworfen. " : "Die Kostenposition dieses Belegs ist eine Korrektur und wurde verworfen. "}Zuerst muss eine neue Korrektur erstellt werden; danach lässt sich hier die neue Version des Belegs hochladen. `,
      link: { to: toEnd, label: "Neue Korrektur der Kostenposition erstellen" },
    } };
  }
  // An open end that is the receipt's own item takes the version with no target.
  if (!correction) return plain;
  // An open correction takes it as the target, unless another receipt hangs there already (`cost_has_active_source`).
  if (!receipts || receipts.state === "pending") return loading;
  if (receipts.state === "failed") return unreadable(end.id);
  const intro = own.status === "confirmed" ? "Die Kostenposition dieses Belegs ist bestätigt und unveränderbar (GoBD). " : "";
  const stays = own.status === "confirmed" ? "an der bestätigten Kostenposition" : own.status === "rejected" ? "an der verworfenen Kostenposition" : "";
  const other = receipts.value.find((receipt) => receipt.status === "active" && receipt.chain_root_id !== doc.chain_root_id);
  if (other) {
    return { form: false, target: null, hint: {
      text: `${intro}An ${single ? "der Korrektur" : "der letzten Korrektur"} der Kostenposition hängt bereits ein anderer Beleg; die neue Version dieses Belegs kann dort nicht angehängt werden. Eine neue Version jenes Belegs lässt sich auf seiner Seite hochladen. `,
      link: { to: `/belege/${other.id}`, label: "Zum anderen Beleg" },
    } };
  }
  return { form: true, target: end.id, hint: {
    text: `${intro}Die neue Version wird an ${single ? "die Korrektur" : "die letzte Korrektur"} der Kostenposition angehängt${stays ? `; die bestehende Version bleibt ${stays} erhalten` : ""}. `,
    link: { to: toEnd, label: single ? "Zur Korrektur der Kostenposition" : "Zur letzten Korrektur der Kostenposition" },
  } };
}

export function InvoiceDocumentDetailPage() {
  const { docId } = useParams<{ docId: string }>();
  const navigate = useNavigate();
  const [doc, setDoc] = useState<InvoiceDocument | null>(null);
  const [categories, setCategories] = useState<CostCategory[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [amountError, setAmountError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  // Verify state
  const [verifyResult, setVerifyResult] = useState<VerifyResult | null>(null);

  // Version upload: its refusal is shown beside the form, and the cost item decides where the new version goes
  const versionFileRef = useRef<HTMLInputElement>(null);
  const [versionError, setVersionError] = useState<string | null>(null);
  const [costChain, setCostChain] = useState<{ key: string; read: Read<CostEntry[]> } | null>(null);
  // The receipts that hang on the cost items the card depends on (`receiptCostIds`), by the ids they were read for
  const [chainReceipts, setChainReceipts] = useState<{ key: string; read: Read<InvoiceDocument[]> } | null>(null);

  const costAttempt = useRef<{ payload: string; key: string } | null>(null);

  // Cost entry creation form (pre-filled from extraction)
  const [showCostForm, setShowCostForm] = useState(false);
  const [costForm, setCostForm] = useState<CostEntryCreate>({
    property_id: "",
    cost_category_id: "",
    invoice_date: "",
    service_period_from: "",
    service_period_to: "",
    gross_amount: "",
    tenant_apportionable: "UMLAGEFAEHIG",
    source: "PDF_IMPORT",
    status: "draft_extracted",
  });

  const reload = useCallback(() => {
    if (!docId) return;
    setLoading(true);
    setError(null);
    setVerifyResult(null);
    Promise.all([
      getInvoiceDocument(docId),
      listCostCategories(),
      listProperties(),
    ])
      .then(([d, c, p]) => {
        setDoc(d);
        setCategories(c);
        setProperties(p);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(String(err));
        }
      })
      .finally(() => setLoading(false));
  }, [docId]);

  useEffect(() => {
    reload();
  }, [reload]);

  // The cost item of the receipt and its corrections: a confirmed one is never changed, so a new version goes to the end of the chain.
  const linkedCostId = doc?.cost_entry_id ?? null;
  useEffect(() => {
    if (!linkedCostId) return;
    let active = true;
    readCorrectionChain(linkedCostId)
      .then((items) => { if (active) setCostChain({ key: linkedCostId, read: { state: "done", value: items } }); })
      .catch(() => { if (active) setCostChain({ key: linkedCostId, read: { state: "failed" } }); });
    return () => { active = false; };
  }, [linkedCostId]);

  // Which receipts hang on the items that matter: the current version of a replaced one, or the receipt of the open correction at the end.
  // A read that belongs to another cost item (the page moved on) counts as not yet answered.
  const chainRead: Read<CostEntry[]> | null = !linkedCostId ? null : costChain?.key === linkedCostId ? costChain.read : PENDING;
  const chain = chainRead?.state === "done" ? chainRead.value : null;
  const costIds = doc ? receiptCostIds(doc, chain).join(",") : "";
  const receiptsRead: Read<InvoiceDocument[]> | null = !costIds ? null : chainReceipts?.key === costIds ? chainReceipts.read : PENDING;
  useEffect(() => {
    if (!costIds) return;
    let active = true;
    Promise.all(costIds.split(",").map((id) => listInvoiceDocuments(id)))
      .then((lists) => { if (active) setChainReceipts({ key: costIds, read: { state: "done", value: lists.flat() } }); })
      .catch(() => { if (active) setChainReceipts({ key: costIds, read: { state: "failed" } }); });
    return () => { active = false; };
  }, [costIds]);

  useEffect(() => {
    if (!docId || !["queued", "running"].includes(doc?.processing_status ?? "")) return;
    let active = true;
    const timer = setTimeout(() => {
      getInvoiceDocument(docId).then((next) => { if (active) setDoc(next); })
        .catch(() => { if (active) setActionError("Status konnte nicht aktualisiert werden. Bitte neu laden."); });
    }, 2000);
    return () => { active = false; clearTimeout(timer); };
  }, [docId, doc]);

  async function handleRetry() {
    if (!docId) return;
    setActionLoading(true);
    setActionError(null);
    try { setDoc(await retryInvoiceExtraction(docId)); }
    catch (err) { setActionError(err instanceof ApiError && err.status === 409 ? INVOICE_RETRY_REFUSED : INVOICE_RETRY_FAILED); }
    finally { setActionLoading(false); }
  }

  async function handleVerify() {
    if (!docId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const result = await verifyInvoiceDocument(docId);
      setVerifyResult(result);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setActionLoading(false);
    }
  }

  async function handleVersionUpload(correctionId: string | null) {
    if (!docId) return;
    const file = versionFileRef.current?.files?.[0];
    if (!file) {
      setVersionError("Bitte zuerst die Datei der neuen Version auswählen.");
      return;
    }
    setActionLoading(true);
    setVersionError(null);
    try {
      const newDoc = await createInvoiceDocumentVersion(docId, file, correctionId ?? undefined);
      // Navigate to the new version
      navigate(`/belege/${newDoc.id}`);
    } catch (err) {
      setVersionError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setActionLoading(false);
    }
  }

  function openCostForm() {
    if (!doc) return;
    const ext = doc.extraction_payload;
    // Find category by suggested code
    let categoryId = "";
    if (ext?.suggested_category_code) {
      const match = categories.find(
        (c) => c.code === ext.suggested_category_code,
      );
      if (match) categoryId = match.id;
    }

    // Pre-fill defaults from category
    const cat = categories.find((c) => c.id === categoryId);

    setCostForm({
      property_id: "",
      cost_category_id: categoryId,
      cost_category_plan_version: cat?.plan_version ?? 1,
      vendor_id: null,
      invoice_date: ext?.invoice_date ?? "",
      service_period_from: ext?.service_period_from ?? "",
      service_period_to: ext?.service_period_to ?? "",
      gross_amount: amountInputValue(ext?.gross_amount),
      vat_amount: amountInputValue(ext?.vat_amount) || null,
      vat_rate: amountInputValue(ext?.vat_rate) || null,
      document_number: ext?.document_number ?? null,
      owner_distribution_key: cat?.owner_distribution_key_default ?? null,
      tenant_distribution_key: cat?.tenant_distribution_key_default ?? null,
      tenant_apportionable: cat?.tenant_apportionability_default ?? "UMLAGEFAEHIG",
      apportionable_tenant_amount: null,
      source: ext?.is_einvoice ? "E_INVOICE" : "PDF_IMPORT",
      status: "draft_extracted",
    });
    setShowCostForm(true);
    setActionError(null);
    setAmountError(null);
  }

  async function handleCostSubmit(e: React.FormEvent) {
    e.preventDefault();
    const amounts = amountReader();
    const body = {
      ...costForm, source_document_id: docId,
      gross_amount: amounts.required("Bruttobetrag", costForm.gross_amount),
      vat_amount: amounts.optional("USt-Betrag", costForm.vat_amount ?? "", null),
      vat_rate: amounts.optional("USt-Satz", costForm.vat_rate ?? "", null),
    };
    setAmountError(amounts.refusal?.message ?? null);
    if (amounts.refusal) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const payload = JSON.stringify(body);
      if (costAttempt.current?.payload !== payload) {
        costAttempt.current = { payload, key: crypto.randomUUID() };
      }
      const entry = await createCostEntry(body, costAttempt.current.key);
      // Navigate to the new cost entry
      navigate(`/kosten/${entry.id}`);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setActionLoading(false);
    }
  }

  if (loading) return <p>Lade…</p>;
  if (error && !doc) return <p className="error-text">{error}</p>;
  if (!doc) return <p className="error-text">Beleg nicht gefunden.</p>;

  const ext = doc.extraction_payload;
  const isReleased = doc.released_at !== null;
  // A confirmed cost item and its receipt are frozen: the card says where a new version can go (the API enforces the same rule).
  const card = versionCard(doc, chainRead, receiptsRead);

  return (
    <div>
      <p style={{ marginBottom: "0.5rem" }}>
        <Link to="/belege" className="link">
          &larr; Alle Belege
        </Link>
      </p>
      <p><InvoiceProcessingStatus document={doc} /></p>
      <InvoiceProcessingExplanation document={doc} />
      {["legacy", "needs_review", "unsupported", "unavailable", "timeout", "failed", "canceled"].includes(doc.processing_status) && !doc.released_at && doc.status === "active" && (
        <button className="btn" onClick={handleRetry} disabled={actionLoading}>Verarbeitung erneut starten</button>
      )}
      <h1>
        Beleg: {doc.original_filename ?? "Ohne Name"}{" "}
        <span
          className={`badge ${doc.status === "active" ? "badge--confirmed" : "badge--superseded"}`}
          style={{ fontSize: "0.8rem", verticalAlign: "middle" }}
        >
          {doc.status}
        </span>
        {isReleased && (
          <span
            className="badge badge--weg"
            style={{
              fontSize: "0.8rem",
              verticalAlign: "middle",
              marginLeft: "0.25rem",
            }}
          >
            freigegeben
          </span>
        )}
      </h1>

      {error && <p className="error-text">{error}</p>}
      {actionError && <p className="error-text">{actionError}</p>}

      {/* GoBD notice for released documents */}
      {isReleased && (
        <div
          className="card"
          style={{
            marginBottom: "1rem",
            background: "#fff8e1",
            borderColor: "#ffcc02",
          }}
        >
          <strong>GoBD:</strong> Dieser Beleg ist freigegeben und unveränderbar.
          Korrekturen erzeugen eine neue Version mit Bezug zum Original.
        </div>
      )}

      {/* Document metadata */}
      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Dokumenteigenschaften</h2>
        <table className="info-table">
          <tbody>
            <tr>
              <td>Dateiname</td>
              <td>{doc.original_filename ?? "—"}</td>
            </tr>
            <tr>
              <td>MIME-Typ</td>
              <td>{doc.mime_type}</td>
            </tr>
            <tr>
              <td>Größe</td>
              <td>{formatBytes(doc.content_byte_size)}</td>
            </tr>
            <tr>
              <td>Version</td>
              <td>v{doc.version}</td>
            </tr>
            <tr>
              <td>SHA-256</td>
              <td>
                <code style={{ fontSize: "0.78rem", wordBreak: "break-all" }}>
                  {doc.content_sha256}
                </code>
              </td>
            </tr>
            <tr>
              <td>Ketten-Root</td>
              <td>
                <code>{doc.chain_root_id.slice(0, 12)}…</code>
              </td>
            </tr>
            {doc.supersedes_id && (
              <tr>
                <td>Ersetzt</td>
                <td>
                  <Link to={`/belege/${doc.supersedes_id}`} className="link">
                    Vorgängerversion
                  </Link>
                </td>
              </tr>
            )}
            {doc.cost_entry_id && (
              <tr>
                <td>Kostenposition</td>
                <td>
                  <Link
                    to={`/kosten/${doc.cost_entry_id}`}
                    className="link"
                  >
                    Verknüpfte Kostenposition
                  </Link>
                </td>
              </tr>
            )}
            {doc.released_at && (
              <tr>
                <td>Freigegeben am</td>
                <td>{formatDateTime(doc.released_at)}</td>
              </tr>
            )}
            {doc.retention_until && (
              <tr>
                <td>Aufbewahrung bis</td>
                <td>{formatDate(doc.retention_until)}</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* Actions */}
      <div
        style={{
          display: "flex",
          gap: "0.5rem",
          marginBottom: "1.5rem",
          flexWrap: "wrap",
          alignItems: "center",
        }}
      >
        <a
          href={invoiceDocumentContentUrl(doc.id)}
          target="_blank"
          rel="noopener noreferrer"
          className="btn btn--primary"
        >
          Dokument ansehen
        </a>
        <button
          className="btn"
          onClick={handleVerify}
          disabled={actionLoading}
        >
          Integrität prüfen
        </button>
        {!doc.cost_entry_id && doc.status === "active" && !doc.released_at && (
          <button
            className="btn btn--primary"
            onClick={openCostForm}
            disabled={actionLoading}
          >
            Kostenposition erstellen
          </button>
        )}
      </div>

      {/* Verify result */}
      {verifyResult && (
        <div
          className="card"
          style={{
            marginBottom: "1.5rem",
            background: verifyResult.integrity_ok ? "#e8f5e9" : "#ffebee",
            borderColor: verifyResult.integrity_ok ? "#4caf50" : "#f44336",
          }}
        >
          <strong>
            Integritätsprüfung:{" "}
            {verifyResult.integrity_ok ? "OK" : "FEHLGESCHLAGEN"}
          </strong>
          <br />
          <code style={{ fontSize: "0.78rem" }}>
            SHA-256: {verifyResult.content_sha256}
          </code>
        </div>
      )}

      {/* What the model-assisted processing of this invoice has cost so far */}
      <InvoiceModelUsage documentId={doc.id} processingStatus={doc.processing_status} />

      {/* Extraction payload review: not for the empty stub of an upload, which no attempt has filled */}
      {ext && hasProposal(ext) && (
        <div className="card" style={{ marginBottom: "1.5rem" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.5rem" }}>
            <h2 style={{ margin: 0 }}>Extrahierte Felder</h2>
            {ext.is_einvoice && (
              <Badge tone="primary">
                Als E-Rechnung erkannt
                {ext.source_format && (
                  <span style={{ opacity: 0.7, marginLeft: "0.25em" }}>
                    ({FORMAT_LABELS[ext.source_format] ?? ext.source_format})
                  </span>
                )}
              </Badge>
            )}
          </div>
          <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", marginBottom: "0.75rem" }}>
            Gesamtkonfidenz:{" "}
            <span style={{ color: confidenceColor(ext.confidence), fontWeight: 600 }}>
              {confidenceLabel(ext.confidence)} ({(ext.confidence * 100).toFixed(0)}%)
            </span>
          </p>
          <dl className="extraction-fields">
            <ExtractionRow
              label="Lieferant"
              value={ext.vendor_name}
              fieldConf={ext.field_confidences?.vendor_name}
            />
            <ExtractionRow
              label="Rechnungsdatum"
              value={shown(ext.invoice_date, formatDate)}
              fieldConf={ext.field_confidences?.invoice_date}
            />
            <ExtractionRow
              label="Belegnummer"
              value={ext.document_number}
              fieldConf={ext.field_confidences?.document_number}
            />
            <ExtractionRow
              label="Bruttobetrag"
              value={shown(ext.gross_amount, formatDecimalMoney)}
              fieldConf={ext.field_confidences?.gross_amount}
            />
            <ExtractionRow
              label="USt-Betrag"
              value={shown(ext.vat_amount, formatDecimalMoney)}
              fieldConf={ext.field_confidences?.vat_amount}
            />
            <ExtractionRow
              label="USt-Satz"
              value={shown(ext.vat_rate, formatPercent)}
              fieldConf={ext.field_confidences?.vat_rate}
            />
            <ExtractionRow
              label="Leistungszeitraum von"
              value={shown(ext.service_period_from, formatDate)}
              fieldConf={ext.field_confidences?.service_period_from}
            />
            <ExtractionRow
              label="Leistungszeitraum bis"
              value={shown(ext.service_period_to, formatDate)}
              fieldConf={ext.field_confidences?.service_period_to}
            />
            <ExtractionRow
              label="Kategorievorschlag"
              value={shown(ext.suggested_category_code, code => categories.find(c => c.code === code)?.label ?? code)}
              fieldConf={ext.field_confidences?.suggested_category_code}
            />
            <ExtractionRow
              label="IBAN des Rechnungsstellers"
              value={ext.vendor_iban ? formatIban(ext.vendor_iban) : null}
              fieldConf={ext.field_confidences?.vendor_iban}
            />
          </dl>
        </div>
      )}

      {/* New version upload */}
      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Neue Version hochladen</h2>
        {card.hint ? (
          <p
            role={card.hint.role}
            className={card.hint.role === "alert" ? "error-text" : undefined}
            style={{
              fontSize: "0.85rem",
              color: card.hint.role === "alert" ? undefined : "var(--text-muted)",
              marginBottom: "0.75rem",
            }}
          >
            {card.hint.text}
            {card.hint.link && (
              <Link to={card.hint.link.to} className="link">
                {card.hint.link.label}
              </Link>
            )}
          </p>
        ) : (
          <p
            style={{
              fontSize: "0.85rem",
              color: "var(--text-muted)",
              marginBottom: "0.75rem",
            }}
          >
            Die bestehende Version bleibt erhalten (GoBD). Es wird eine neue
            Version in der Belegkette angelegt.
          </p>
        )}
        {card.form && (
          <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
            <input
              ref={versionFileRef}
              type="file"
              aria-label="Datei der neuen Version"
              accept="application/pdf,application/xml,text/xml"
              style={{ fontSize: "0.85rem" }}
              onChange={() => setVersionError(null)}
            />
            <button
              className="btn"
              onClick={() => handleVersionUpload(card.target)}
              disabled={actionLoading}
            >
              {actionLoading ? "Hochladen…" : "Version erstellen"}
            </button>
          </div>
        )}
        {versionError && <p role="alert" className="error-text">{versionError}</p>}
      </div>

      {/* Cost entry creation form (pre-filled from extraction) */}
      {showCostForm && (
        <div className="card" style={{ marginBottom: "1.5rem" }}>
          <h2>Kostenposition aus Beleg erstellen</h2>
          <p
            style={{
              fontSize: "0.85rem",
              color: "var(--text-muted)",
              marginBottom: "0.75rem",
            }}
          >
            Die erkannten Felder wurden vorbelegt. Bitte prüfen und
            ergänzen Sie die Daten, bevor Sie den Entwurf speichern.
          </p>
          <form onSubmit={handleCostSubmit} className="select-caption-grid form-grid">
            <label>
              Objekt *
              <Select
                aria-label="Objekt *"
                required
                value={costForm.property_id}
                onChange={(e) =>
                  setCostForm({ ...costForm, accounting_scope_id: null, property_id: e.target.value })
                }
              >
                <option value="">-- Objekt wählen --</option>
                {properties.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Kategorie *
              <Select
                aria-label="Kategorie *"
                required
                value={costForm.cost_category_id}
                onChange={(e) => {
                  const cat = categories.find((c) => c.id === e.target.value);
                  setCostForm({
                    ...costForm,
                    cost_category_id: e.target.value,
                    cost_category_plan_version: cat?.plan_version ?? 1,
                    tenant_apportionable:
                      cat?.tenant_apportionability_default ?? costForm.tenant_apportionable,
                    owner_distribution_key:
                      cat?.owner_distribution_key_default ?? costForm.owner_distribution_key,
                    tenant_distribution_key:
                      cat?.tenant_distribution_key_default ?? costForm.tenant_distribution_key,
                  });
                }}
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
              Rechnungsdatum *
              <input
                type="date"
                required
                value={costForm.invoice_date}
                onChange={(e) =>
                  setCostForm({ ...costForm, invoice_date: e.target.value })
                }
              />
            </label>
            <label>
              Leistungszeitraum von *
              <input
                type="date"
                required
                value={costForm.service_period_from}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
                    service_period_from: e.target.value,
                  })
                }
              />
            </label>
            <label>
              Leistungszeitraum bis *
              <input
                type="date"
                required
                value={costForm.service_period_to}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
                    service_period_to: e.target.value,
                  })
                }
              />
            </label>
            <label>
              Bruttobetrag *
              <input
                type="text"
                required
                inputMode="decimal"
                placeholder="700,00"
                value={costForm.gross_amount}
                onChange={(e) =>
                  setCostForm({ ...costForm, gross_amount: e.target.value })
                }
              />
            </label>
            <label>
              USt-Betrag
              <input
                type="text"
                inputMode="decimal"
                value={costForm.vat_amount ?? ""}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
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
                value={costForm.vat_rate ?? ""}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
                    vat_rate: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Belegnummer
              <input
                type="text"
                value={costForm.document_number ?? ""}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
                    document_number: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Umlagefähigkeit *
              <Select
                aria-label="Umlagefähigkeit *"
                required
                value={costForm.tenant_apportionable}
                onChange={(e) =>
                  setCostForm({
                    ...costForm,
                    tenant_apportionable: e.target.value,
                  })
                }
              >
                <option value="UMLAGEFAEHIG">Voll umlagefähig</option>
                <option value="TEILWEISE_PRUEFEN">Teilweise umlagefähig</option>
                <option value="NICHT_UMLAGEFAEHIG">Nicht umlagefähig</option>
              </Select>
            </label>
            <AccountingScopeSelector key={costForm.property_id} propertyId={costForm.property_id} value={costForm.accounting_scope_id} onChange={id => setCostForm({ ...costForm, accounting_scope_id: id })} />
            {amountError && <p role="alert" className="error-text form-full-width">{amountError}</p>}
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={actionLoading}
              >
                {actionLoading ? "Erstellen…" : "Entwurf erstellen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setShowCostForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

/** Helper component: one row of extraction data with confidence indicator. */
function ExtractionRow({
  label,
  value,
  fieldConf,
}: {
  label: string;
  value: string | null;
  fieldConf?: number;
}) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {value ?? (
          <span style={{ color: "var(--text-muted)", fontStyle: "italic" }}>
            nicht erkannt
          </span>
        )}
        {fieldConf !== undefined && fieldConf > 0 && (
          <span
            style={{
              marginLeft: "0.5rem",
              fontSize: "0.75rem",
              color: confidenceColor(fieldConf),
              fontWeight: 500,
              whiteSpace: "nowrap",
            }}
          >
            ({(fieldConf * 100).toFixed(0)}%)
          </span>
        )}
      </dd>
    </div>
  );
}
