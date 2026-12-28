import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { runLabel } from "../lib/domainLabels";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Settlement runs list page -- Abrechnungen (BK) with filter by property and status.
 *
 * M3 Betriebskostenabrechnung: list / create / navigate to detail.
 * Status badges: Entwurf (draft) / Finalisiert (finalized).
 */

import { useListReturnState } from "../lib/listNavigation";
import "./SettlementJourney.css";
import { SettlementContext } from "../components/SettlementContext";
import { settlementContext, settlementResult } from "../lib/settlementContext";
import { SettlementPeriodSelect } from "../components/SettlementPeriodSelect";
import { useEffect, useState, useCallback, useRef } from "react";
import { Link, useLocation, useSearchParams, useNavigate } from "react-router-dom";
import {
  listSettlements,
  listProperties,
  listLeases,
  listUnits,
  listTenantProfiles,
  listPersons,
  createSettlement,
  createSettlementBatch,
} from "../api/endpoints";
import type {
  SettlementRun,
  SettlementRunCreate,
  SettlementBatchCreate,
  SettlementBatchResult,
  Property,
  LeaseRecord,
  Unit,
  TenantProfile,
  Person,
} from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { formatDate } from "../lib/format";
import { useAuth } from "../auth/useAuth";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { parseGermanAmount } from "../lib/germanAmount";

const STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Alle Status" },
  { value: "draft", label: "Entwurf" },
  { value: "finalized", label: "Finalisiert" },
];

const STATUS_LABELS: Record<string, string> = {
  draft: "Entwurf",
  finalized: "Finalisiert",
};

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  finalized: "badge--confirmed",
};

function makeEmptyForm(): SettlementRunCreate {
  return {
    property_id: "",
    lease_agreement_id: "",
    period_start: "",
    period_end: "",
    advance_payments_total: null,
    heating_advance_payments_total: null,
    management_mandate_id: null,
  };
}

export function SettlementsPage() {
  const listReturnState = useListReturnState();
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  // The result of a deletion on a detail page arrives with the navigation and is not kept in the history entry.
  const [notice, setNotice] = useState<string | null>(() => (location.state as { notice?: string } | null)?.notice ?? null);
  useEffect(() => {
    if (location.state) navigate(`${location.pathname}${location.search}`, { replace: true, state: null });
  }, [location, navigate]);
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [showBatch, setShowBatch] = useState(false);
  const [batchForm, setBatchForm] = useState<SettlementBatchCreate>({ property_id: "", period_start: "", period_end: "", accounting_scope_id: null });
  const [batchResult, setBatchResult] = useState<SettlementBatchResult | null>(null);
  const [batchError, setBatchError] = useState<string | null>(null);
  const [batchSaving, setBatchSaving] = useState(false);
  const [batchScopeValid, setBatchScopeValid] = useState(true);
  const batchLock = useRef(false);
  const batchGeneration = useRef(0);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; batchGeneration.current += 1; };
  }, []);
  const [runs, setRuns] = useState<SettlementRun[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [createError, setCreateError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<SettlementRunCreate>(makeEmptyForm());
  const [saving, setSaving] = useState(false);
  const [advanceErrors, setAdvanceErrors] = useState({ operating: false, heating: false });

  const statusFilter = searchParams.get("status") ?? "";
  const propertyFilter = searchParams.get("property_id") ?? "";

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    Promise.all([
      listSettlements(propertyFilter || undefined),
      listProperties(),
      listLeases(),
      listUnits(),
      listTenantProfiles(),
      listPersons(),
    ])
      .then(([s, p, l, u, tp, per]) => {
        let filtered = s;
        if (statusFilter) {
          filtered = s.filter((r) => r.status === statusFilter);
        }
        setRuns(filtered);
        setProperties(p);
        setLeases(l);
        setUnits(u);
        setTenantProfiles(tp);
        setPersons(per);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => setLoading(false));
  }, [statusFilter, propertyFilter]);

  useEffect(() => {
    reload();
  }, [reload]);

  function setFilter(key: string, value: string) {
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    setSearchParams(next, { replace: true });
  }

  const records = { properties, leases, units, tenantProfiles, persons };
  const formContext = settlementContext(form, records);
  function leaseLabel(context: ReturnType<typeof settlementContext>): string {
    return `${context.unit} — ${context.tenant} (${context.occupancy})`;
  }
  const leaseContext = (id: string) => settlementContext({ property_id: "", lease_agreement_id: id, period_start: "", period_end: "" }, records);

  const propertyUnits = new Set(units.filter(unit => unit.property_id === form.property_id).map(unit => unit.id));
  const propertyLeases = form.property_id ? leases.filter(lease => propertyUnits.has(lease.unit_id)) : [];

  function openCreate() {
    setCreateError(null);
    if (batchLock.current) return;
    batchGeneration.current += 1;
    setShowBatch(false);
    setBatchResult(null);
    setForm(makeEmptyForm());
    setAdvanceErrors({ operating: false, heating: false });
    setShowForm(true);
  }

  function openBatch() {
    if (!canWrite || batchLock.current || saving) return;
    batchGeneration.current += 1;
    setShowForm(false);
    setBatchForm({ property_id: properties.some(p => p.id === propertyFilter) ? propertyFilter : "", period_start: "", period_end: "", accounting_scope_id: null });
    setBatchResult(null);
    setBatchError(null);
    setBatchScopeValid(true);
    setShowBatch(true);
  }

  function changeBatchForm(next: SettlementBatchCreate) {
    batchGeneration.current += 1;
    setBatchForm(next);
    setBatchResult(null);
    setBatchError(null);
  }

  async function handleBatchSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canWrite || batchLock.current) return;
    if (!properties.some(p => p.id === batchForm.property_id) || !batchForm.period_start || !batchForm.period_end) {
      setBatchError("Bitte Objekt und Zeitraum vollständig angeben.");
      return;
    }
    if (batchForm.period_start > batchForm.period_end) {
      setBatchError("Zeitraum bis darf nicht vor Zeitraum von liegen.");
      return;
    }
    if (!batchScopeValid) {
      setBatchError("Bitte einen gültigen Abrechnungskreis wählen.");
      return;
    }
    batchLock.current = true;
    setBatchSaving(true);
    setBatchError(null);
    setBatchResult(null);
    const generation = ++batchGeneration.current;
    try {
      const result = await createSettlementBatch(batchForm);
      if (!mounted.current || generation !== batchGeneration.current) return;
      setBatchResult(result);
      reload();
    } catch (err) {
      if (!mounted.current || generation !== batchGeneration.current) return;
      setBatchError(err instanceof Error ? err.message : String(err));
    } finally {
      batchLock.current = false;
      if (mounted.current) setBatchSaving(false);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.property_id || !form.lease_agreement_id || !form.period_start || !form.period_end) {
      setCreateError("Bitte wählen Sie Objekt, Mietvertrag und Abrechnungszeitraum.");
      return;
    }
    const operating = form.advance_payments_total == null ? null : parseGermanAmount(form.advance_payments_total);
    const heating = form.heating_advance_payments_total == null ? null : parseGermanAmount(form.heating_advance_payments_total);
    const errors = {
      operating: form.advance_payments_total != null && operating === null,
      heating: form.heating_advance_payments_total != null && heating === null,
    };
    setAdvanceErrors(errors);
    if (errors.operating || errors.heating) return;
    setSaving(true);
    setCreateError(null);
    try {
      const created = await createSettlement({ ...form,
        advance_payments_total: operating,
        heating_advance_payments_total: heating,
      });
      setShowForm(false);
      navigate(`/abrechnungen/${created.id}`);
    } catch (err) {
      if (err instanceof ApiError) {
        setCreateError(err.message);
      } else {
        setCreateError(String(err));
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="today settlement-journey min-w-0">
      <header className={headerRow}>
        <h1>Abrechnungen</h1>
        {canWrite && <div className="actions">
          <button className="btn btn--primary" onClick={openCreate} disabled={batchSaving}>
            + Neue Abrechnung
          </button>
          <button className="btn" onClick={openBatch} disabled={batchSaving || saving}>BK-Sammellauf</button>
        </div>}
      </header>

      {!loading && !error && !properties.length && <Notice tone="info">Keine Objekte vorhanden. Legen Sie unter „Objekte“ ein Objekt an.</Notice>}

      {/* Filters */}
      <div className="grid gap-4 sm:grid-cols-2">
        <Select
          aria-label="Statusfilter"
          value={statusFilter}
          onChange={(e) => setFilter("status", e.target.value)}
          className="w-full"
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
          className="w-full"
        >
          <option value="">Alle Objekte</option>
          {properties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </Select>
      </div>

      {notice && <Notice tone="success" sticky onClose={() => setNotice(null)}>{notice}</Notice>}

      {showBatch && canWrite && (
        <section aria-label="BK-Sammellauf" className="card">
          <h2>BK-Sammellauf</h2>
          <form onSubmit={handleBatchSubmit} noValidate>
            <fieldset disabled={batchSaving} className="select-caption-grid form-grid [&>*]:min-w-0 [&_.ui-select]:w-full [&>*]:!my-0">
              <label>
                Objekt *
                <Select aria-label="Objekt *" required value={batchForm.property_id} onChange={e => {
                  setBatchScopeValid(true);
                  changeBatchForm({ ...batchForm, property_id: e.target.value, accounting_scope_id: null, period_start: "", period_end: "" });
                }}>
                  <option value="">Objekt wählen</option>
                  {properties.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                </Select>
              </label>
              <SettlementPeriodSelect key={`period-${batchForm.property_id}`} propertyId={batchForm.property_id}
                start={batchForm.period_start} end={batchForm.period_end}
                onSelect={period => changeBatchForm({ ...batchForm, period_start: period.period_start, period_end: period.period_end })} />
              <label>Zeitraum von *<DateField required value={batchForm.period_start} onChange={e => changeBatchForm({ ...batchForm, period_start: e.target.value })} /></label>
              <label>Zeitraum bis *<DateField required value={batchForm.period_end} onChange={e => changeBatchForm({ ...batchForm, period_end: e.target.value })} /></label>
              <AccountingScopeSelector key={batchForm.property_id} propertyId={batchForm.property_id} kind="MIET" value={batchForm.accounting_scope_id} onChange={id => changeBatchForm({ ...batchForm, accounting_scope_id: id })} onValidityChange={setBatchScopeValid} />
              <div className="actions form-full-width">
                <button type="submit" className="btn btn--primary" disabled={batchSaving}>Entwürfe anlegen</button>
                <button type="button" className="btn" disabled={batchSaving} onClick={() => {
                  batchGeneration.current += 1;
                  setShowBatch(false);
                  setBatchResult(null);
                  setBatchError(null);
                }}>Abbrechen</button>
              </div>
            </fieldset>
          </form>
          {batchError && <Notice tone="error">{batchError}</Notice>}
          {batchResult && <Notice tone="success" sticky onClose={() => setBatchResult(null)}>{batchResult.created.length} Entwürfe angelegt · {batchResult.skipped.length} bereits vorhanden</Notice>}
          {batchResult?.errors?.map(item => <Notice tone="error" key={item.lease_agreement_id}>
            {leaseLabel(leaseContext(item.lease_agreement_id))}: {item.error}
          </Notice>)}
        </section>
      )}

      {showForm && canWrite && (
        <div className="card">
          <h2>Neue Abrechnung anlegen</h2>
          {createError && <Notice tone="error">{createError}</Notice>}
          <form onSubmit={handleSubmit} className="select-caption-grid form-grid [&>*]:min-w-0 [&_.ui-select]:w-full [&>*]:!my-0">
            <label>
              Objekt *
              <Select
                aria-label="Objekt *"
                required
                value={form.property_id}
                onChange={(e) =>
                  setForm({ ...form, accounting_scope_id: null, property_id: e.target.value, lease_agreement_id: "", period_start: "", period_end: "" })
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
              Mietvertrag *
              <Select
                aria-label="Mietvertrag *"
                required
                value={form.lease_agreement_id}
                onChange={(e) =>
                  setForm({ ...form, lease_agreement_id: e.target.value, period_start: "", period_end: "" })
                }
              >
                <option value="">Mietvertrag wählen</option>
                {propertyLeases.map((l) => {
                  const { tenant, unit, occupancy } = leaseContext(l.id);
                  // The tenant's name first: the leases come in its order.
                  return <option key={l.id} value={l.id}>{`${tenant} — ${unit} (${occupancy})`}</option>;
                })}
              </Select>
            </label>
            {form.property_id && !propertyLeases.length && <Notice tone="info">Keine Mietverträge vorhanden. Legen Sie in der Einheit einen Mietvertrag an.</Notice>}
            <SettlementPeriodSelect key={`period-${form.property_id}-${form.lease_agreement_id}`} propertyId={form.property_id}
              lease={propertyLeases.find(lease => lease.id === form.lease_agreement_id)}
              start={form.period_start} end={form.period_end}
              onSelect={period => setForm(current => ({ ...current, period_start: period.period_start, period_end: period.period_end }))} />
            <label>
              Abrechnungszeitraum von *
              <DateField
                required
                value={form.period_start}
                onChange={(e) =>
                  setForm({ ...form, period_start: e.target.value })
                }
              />
            </label>
            <label>
              Abrechnungszeitraum bis *
              <DateField
                required
                value={form.period_end}
                onChange={(e) =>
                  setForm({ ...form, period_end: e.target.value })
                }
              />
            </label>
            {form.property_id && <div className="settlement-form-context"><SettlementContext context={formContext} /></div>}
            <label>
              Betriebskosten-Vorauszahlung (EUR)
              <input
                type="text"
                inputMode="decimal"
                placeholder="700,00"
                value={form.advance_payments_total ?? ""}
                aria-invalid={advanceErrors.operating}
                aria-describedby={advanceErrors.operating ? "operating-advance-error" : undefined}
                onChange={(e) =>
                  setForm({
                    ...form,
                    advance_payments_total: e.target.value || null,
                  })
                }
              />
            </label>
            <label>Heizkosten-Vorauszahlung (EUR)
              <input type="text" inputMode="decimal" value={form.heating_advance_payments_total ?? ""}
                aria-invalid={advanceErrors.heating}
                aria-describedby={advanceErrors.heating ? "heating-advance-error" : undefined}
                onChange={(e) => setForm({ ...form, heating_advance_payments_total: e.target.value || null })} />
            </label>
            {advanceErrors.operating && <p id="operating-advance-error" role="alert" className="error-text">Bitte geben Sie die Betriebskosten-Vorauszahlung als gültigen EUR-Betrag ein.</p>}
            {advanceErrors.heating && <p id="heating-advance-error" role="alert" className="error-text">Bitte geben Sie die Heizkosten-Vorauszahlung als gültigen EUR-Betrag ein.</p>}
            <label>
              Abrechnungstyp
              <input type="text" value="BK (Betriebskosten)" disabled />
            </label>
            <AccountingScopeSelector key={form.property_id} propertyId={form.property_id} value={form.accounting_scope_id} onChange={id => setForm({ ...form, accounting_scope_id: id })} kind="MIET" />
            <div className="actions form-full-width">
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

      <div className="card">
        <ListState flush loading={loading} error={error} retry={reload}
          empty={runs.length === 0 ? "Keine Abrechnungen vorhanden." : null} />
        {!loading && !error && runs.length > 0 && (
          <DataTable wide>
            <thead>
              <tr>
                <th>Zeitraum</th>
                <th>Objekt</th>
                <th>Mietvertrag</th>
                <th>Typ</th>
                <th className="numeric">Ergebnis</th>
                <th>Status</th>
                <th>Aktion</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => (
                <tr key={run.id}>
                  <td data-label="Zeitraum">
                    {formatDate(run.period_start)} bis {formatDate(run.period_end)}
                  </td>
                  <td data-label="Objekt"><BreakableText>{settlementContext(run, records).property}</BreakableText></td>
                  <td data-label="Mietvertrag">
                    <BreakableText>{run.lease_agreement_id
                      ? leaseLabel(settlementContext(run, records))
                      : "—"}</BreakableText>
                  </td>
                  <td data-label="Typ">{runLabel(run.run_type)}</td>
                  <td data-label="Ergebnis" className="numeric">
                    {settlementResult(run.balance ?? null).text}
                  </td>
                  <td data-label="Status">
                    <span
                      className={`badge ${STATUS_CSS[run.status] ?? ""}`}
                    >
                      {STATUS_LABELS[run.status] ?? "Unbekannter Status"}
                    </span>
                  </td>
                  <td data-label="Aktion">
                    <Link
                      to={`/abrechnungen/${run.id}`} state={listReturnState}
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
