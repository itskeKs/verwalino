import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import "./IntakeJourney.css";
import { ListState } from "../components/ui/list-state";
import { categoryLabel } from "../lib/domainLabels";
import { ApportionabilityOptions } from "../components/ApportionabilityOptions";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Cost entries list page -- shows all Kostenpositionen with status/property filter.
 *
 * M2 GoBD-Belegfluss: cost_entry CRUD + state machine.
 * Status badges for draft_extracted / needs_review / confirmed / rejected / superseded.
 * Inline creation with category defaults pre-populated.
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useState, useCallback, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  exportCostEntriesCsv,
  listCostEntries,
  listCostCategories,
  listPersons,
  listProperties,
  listVendors,
  createCostEntry,
} from "../api/endpoints";
import type {
  CostEntry,
  CostCategory,
  CostEntryCreate,
  CostEntryStatus,
  Person,
  Property,
  Vendor,
} from "../api/types";
import type { CostEntryListQuery } from "../api/endpoints";
import { ApiError, errorMessage } from "../api/client";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { rentAmount } from "../lib/rentAmount";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { SourceBadge } from "../components/SourceBadge";
import {
  toDbApportionability,
  toDbDistributionKey,
  fromDbApportionability,
  fromDbDistributionKey,
  DISTRIBUTION_KEY_LABELS,
} from "../lib/costVocabulary";
import { BreakableText } from "../components/ui/BreakableText";

const STATUS_OPTIONS: { value: CostEntryStatus | ""; label: string }[] = [
  { value: "", label: "Alle Status" },
  { value: "draft_extracted", label: "Entwurf (extrahiert)" },
  { value: "needs_review", label: "Prüfung nötig" },
  { value: "confirmed", label: "Bestätigt" },
  { value: "rejected", label: "Verworfen" },
  { value: "superseded", label: "Ersetzt" },
];

const STATUS_LABELS: Record<string, string> = {
  draft_extracted: "Entwurf",
  needs_review: "Prüfung",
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

function makeEmptyForm(): CostEntryCreate {
  return {
    property_id: "",
    cost_category_id: "",
    cost_category_plan_version: 1,
    vendor_id: null,
    invoice_date: "",
    service_period_from: "",
    service_period_to: "",
    gross_amount: "",
    vat_amount: null,
    vat_rate: null,
    document_number: null,
    owner_distribution_key: null,
    tenant_distribution_key: null,
    tenant_apportionable: "full",
    apportionable_tenant_amount: null,
    source: "MANUAL",
    status: "needs_review",
  };
}

/** Each vendor by the company or full name and the town of its person, sorted by name. A vendor whose person cannot be read is
 *  numbered in a stable order, never named by its id. */
function vendorChoices(vendors: Vendor[], persons: Person[]) {
  let unnamed = 0;
  return [...vendors].sort((a, b) => a.id.localeCompare(b.id)).map((vendor) => {
    const person = persons.find((item) => item.id === vendor.person_id);
    const name = person && (person.company_name || [person.first_name, person.last_name].filter(Boolean).join(" "));
    const parts = name ? [name, person.city] : [`Dienstleister ${++unnamed}`, vendor.vat_id && `USt-IdNr. ${vendor.vat_id}`];
    return { id: vendor.id, label: parts.filter(Boolean).join(" · ") };
  }).sort((a, b) => a.label.localeCompare(b.label, "de", { numeric: true }));
}

export function CostEntriesPage() {
  const listReturnState = useListReturnState();
  const [searchParams, setSearchParams] = useSearchParams();
  const [entries, setEntries] = useState<CostEntry[]>([]);
  const [categories, setCategories] = useState<CostCategory[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<CostEntryCreate>(makeEmptyForm());
  const [saving, setSaving] = useState(false);
  const [amountError, setAmountError] = useState<{ field: string; message: string } | null>(null);
  const [loaded, setLoaded] = useState<{ query: CostEntryListQuery; key: string } | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const lifecycle = useRef({ mounted: false, generation: 0, downloading: false });

  useEffect(() => {
    const state = lifecycle.current;
    state.mounted = true;
    return () => { state.mounted = false; state.generation++; };
  }, []);

  const statusFilter = searchParams.get("status") ?? "";
  const propertyFilter = searchParams.get("property_id") ?? "";
  const queryKey = JSON.stringify([statusFilter, propertyFilter]);

  const reload = useCallback(() => {
    const generation = ++lifecycle.current.generation;
    const current = () => lifecycle.current.mounted && lifecycle.current.generation === generation;
    lifecycle.current.downloading = false;
    setDownloading(false);
    setDownloadError(null);
    setLoaded(null);
    setLoading(true);
    setError(null);
    const params: CostEntryListQuery = {};
    if (statusFilter) params.status = statusFilter;
    if (propertyFilter) params.property_id = propertyFilter;
    Promise.all([
      listCostEntries(params),
      listCostCategories(),
      listProperties(),
      listVendors(),
      // Only names the vendors: a refused or failed read does not take the list away.
      listPersons().catch(() => [] as Person[]),
    ])
      .then(([e, c, p, v, names]) => {
        if (!current()) return;
        setLoaded({ query: params, key: queryKey });
        setEntries(e);
        setCategories(c);
        setProperties(p);
        setVendors(v);
        setPersons(names);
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
  }, [statusFilter, propertyFilter, queryKey]);

  useEffect(() => {
    reload();
  }, [reload]);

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
      const blob = await exportCostEntriesCsv(loaded.query);
      if (!current()) return;
      const anchor = document.createElement("a");
      const url = URL.createObjectURL(blob);
      try {
        anchor.href = url;
        anchor.download = "kosten.csv";
        document.body.append(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(url);
      }
    } catch (reason) {
      if (current()) setDownloadError(reason instanceof Error ? errorMessage(reason) : "CSV konnte nicht geladen werden.");
    } finally {
      if (current()) { lifecycle.current.downloading = false; setDownloading(false); }
    }
  }

  function getCategoryLabel(id: string): string {
    const cat = categories.find((c) => c.id === id);
    return categoryLabel(cat);
  }

  function getPropertyName(id: string): string {
    const prop = properties.find((p) => p.id === id);
    return prop ? prop.name : "Objekt nicht verfügbar";
  }

  function onCategoryChange(categoryId: string) {
    const cat = categories.find((c) => c.id === categoryId);
    if (cat) {
      setForm({
        ...form,
        cost_category_id: categoryId,
        cost_category_plan_version: cat.plan_version,
        tenant_apportionable: fromDbApportionability(cat.tenant_apportionability_default),
        owner_distribution_key: cat.owner_distribution_key_default
          ? fromDbDistributionKey(cat.owner_distribution_key_default)
          : null,
        tenant_distribution_key: cat.tenant_distribution_key_default
          ? fromDbDistributionKey(cat.tenant_distribution_key_default)
          : null,
      });
    } else {
      setForm({ ...form, cost_category_id: categoryId });
    }
  }

  function openCreate() {
    setSaveError(null);
    setAmountError(null);
    setForm(makeEmptyForm());
    setShowForm(true);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setAmountError(null);
    setSaveError(null);
    const amounts = {
      gross_amount: rentAmount(form.gross_amount),
      vat_amount: form.vat_amount?.trim() ? rentAmount(form.vat_amount) : null,
      vat_rate: form.vat_rate?.trim() ? rentAmount(form.vat_rate) : null,
      apportionable_tenant_amount: form.apportionable_tenant_amount?.trim() ? rentAmount(form.apportionable_tenant_amount) : null,
    };
    for (const [field, label] of [
      ["gross_amount", "den Bruttobetrag"], ["vat_amount", "den USt-Betrag"],
      ["vat_rate", "den USt-Satz"], ["apportionable_tenant_amount", "den umlagefähigen Betrag"],
    ] as const) {
      if (field !== "gross_amount" && !form[field]?.trim()) continue;
      if (amounts[field] === null || (field === "vat_rate" && amounts.vat_rate!.split(".")[0].length > 3)) {
        setAmountError({ field, message: `Bitte geben Sie ${label} als gültigen ${field === "vat_rate" ? "Prozentsatz" : "EUR-Betrag"} ein.` });
        return;
      }
    }
    setSaving(true);
    try {
      // Convert UI values to DB values before sending
      const payload: CostEntryCreate = {
        ...form,
        ...amounts,
        gross_amount: amounts.gross_amount!,
        tenant_apportionable: toDbApportionability(form.tenant_apportionable),
        owner_distribution_key: form.owner_distribution_key
          ? toDbDistributionKey(form.owner_distribution_key)
          : null,
        tenant_distribution_key: form.tenant_distribution_key
          ? toDbDistributionKey(form.tenant_distribution_key)
          : null,
      };
      await createCostEntry(payload);
      setShowForm(false);
      reload();
    } catch (err) {
      setSaveError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="p3-page grid gap-6">
      <div className={headerRow}>
        <h1>Kostenpositionen</h1>
        <button className="btn btn--primary" onClick={openCreate}>
          + Neue Kostenposition
        </button>
      </div>

      {/* Filters */}
      <div className="cost-entry-filters actions">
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
          aria-label="Objektfilter"
          value={propertyFilter}
          onChange={(e) => setFilter("property_id", e.target.value)}
          className="compact-filter"
        >
          <option value="">Alle Objekte</option>
          {properties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </div>

      <div className="actions">
        <button type="button" className="btn" disabled={!currentDataset || downloading} onClick={() => void downloadCsv()}>CSV herunterladen</button>
      </div>
      {downloading && <p>CSV wird geladen…</p>}
      {downloadError && <p role="alert" className="error-text">{downloadError} Bitte CSV herunterladen erneut versuchen.</p>}
      {currentDataset && <div className="grid gap-2">
        <p>Listensumme Brutto: <output aria-label="Listensumme Brutto">{formatMoney(entries.reduce((total, entry) => total + centsFromDecimal(entry.gross_amount), 0n))}</output></p>
        <p>Bruttosumme aller angezeigten Zeilen, einschließlich Entwürfen, verworfenen und ersetzten Kosten sowie negativen Korrekturen je Filter.</p>
      </div>}

      {showForm && (
        <div className="card grid gap-4">
          <h2>Neue Kostenposition anlegen</h2>
          {amountError && <p id="cost-amount-error" role="alert" className="error-text">{amountError.message}</p>}
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid">
            <label>
              Objekt *
              <Select
                required
                value={form.property_id}
                onChange={(e) =>
                  setForm({ ...form, accounting_scope_id: null, property_id: e.target.value })
                }
              >
                <option value="">Objekt wählen</option>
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
                required
                value={form.cost_category_id}
                onChange={(e) => onCategoryChange(e.target.value)}
              >
                <option value="">Kategorie wählen</option>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {categoryLabel(c)}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Dienstleister
              <Select
                value={form.vendor_id ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    vendor_id: e.target.value || null,
                  })
                }
              >
                <option value="">Kein Dienstleister</option>
                {vendorChoices(vendors, persons).map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </Select>
            </label>
            <label>
              Rechnungsdatum *
              <DateField
                required
                value={form.invoice_date}
                onChange={(e) =>
                  setForm({ ...form, invoice_date: e.target.value })
                }
              />
            </label>
            <label>
              Leistungszeitraum von *
              <DateField
                required
                value={form.service_period_from}
                onChange={(e) =>
                  setForm({ ...form, service_period_from: e.target.value })
                }
              />
            </label>
            <label>
              Leistungszeitraum bis *
              <DateField
                required
                value={form.service_period_to}
                onChange={(e) =>
                  setForm({ ...form, service_period_to: e.target.value })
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
                aria-invalid={amountError?.field === "gross_amount"}
                aria-describedby={amountError?.field === "gross_amount" ? "cost-amount-error" : undefined}
                value={form.gross_amount}
                onChange={(e) =>
                  setForm({ ...form, gross_amount: e.target.value })
                }
              />
            </label>
            <label>
              USt-Betrag
              <input
                type="text"
                inputMode="decimal"
                placeholder="700,00"
                aria-invalid={amountError?.field === "vat_amount"}
                aria-describedby={amountError?.field === "vat_amount" ? "cost-amount-error" : undefined}
                value={form.vat_amount ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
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
                placeholder="19,00"
                aria-invalid={amountError?.field === "vat_rate"}
                aria-describedby={amountError?.field === "vat_rate" ? "cost-amount-error" : undefined}
                value={form.vat_rate ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    vat_rate: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Belegnummer
              <input
                type="text"
                value={form.document_number ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    document_number: e.target.value || null,
                  })
                }
              />
            </label>
            <label>
              Verteilerschlüssel Eigentümer
              <Select
                value={form.owner_distribution_key ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    owner_distribution_key: e.target.value || null,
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
                value={form.tenant_distribution_key ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    tenant_distribution_key: e.target.value || null,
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
              Umlagefähigkeit *
              <Select
                required
                value={form.tenant_apportionable}
                onChange={(e) =>
                  setForm({ ...form, tenant_apportionable: e.target.value })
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
                placeholder="700,00"
                aria-invalid={amountError?.field === "apportionable_tenant_amount"}
                aria-describedby={amountError?.field === "apportionable_tenant_amount" ? "cost-amount-error" : undefined}
                value={form.apportionable_tenant_amount ?? ""}
                onChange={(e) =>
                  setForm({
                    ...form,
                    apportionable_tenant_amount: e.target.value || null,
                  })
                }
              />
            </label>
            {(form.property_id || saveError) && <div className="grid gap-2">
              <AccountingScopeSelector key={form.property_id} propertyId={form.property_id} value={form.accounting_scope_id} onChange={id => setForm({ ...form, accounting_scope_id: id })} />
              {saveError && <p role="alert" className="error-text">{saveError}</p>}
            </div>}
            <div className="form-actions">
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
                onClick={() => setShowForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      <ListState flush loading={loading} error={error ? `Liste nicht verfügbar. ${error}` : null}
        retry={reload} empty={null} />
      {!loading && !error && entries.length === 0 && (
        <div className="card grid gap-4">
          <ListState flush loading={false} error={null} empty="Keine Kostenpositionen vorhanden." />
        </div>
      )}
      {currentDataset && entries.length > 0 && (
        <div className="card">
          <DataTable wide>
            <thead>
              <tr>
                <th>Datum</th>
                <th>Kategorie</th>
                <th>Objekt</th>
                <th className="numeric">Brutto</th>
                <th>Status</th>
                <th>Quelle</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <tr key={entry.id}>
                  <td>{formatDate(entry.invoice_date)}</td>
                  <td>{getCategoryLabel(entry.cost_category_id)}</td>
                  <td><BreakableText>{getPropertyName(entry.property_id)}</BreakableText></td>
                  <td className="numeric">
                    {formatMoney(centsFromDecimal(entry.gross_amount))}
                  </td>
                  <td>
                    <span
                      className={`badge ${STATUS_CSS[entry.status] ?? ""}`}
                    >
                      {STATUS_LABELS[entry.status] ?? "Unbekannt"}
                    </span>
                  </td>
                  <td><SourceBadge source={entry.source} /></td>
                  <td>
                    <Link
                      to={`/kosten/${entry.id}`} state={listReturnState}
                      className="btn btn--small"
                    >
                      Details
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      )}
    </div>
  );
}
