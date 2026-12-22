import { Select } from "../components/ui/select";
/**
 * Dunning notices list page -- Mahnungen with filters, creation form,
 * and navigation to detail view.
 *
 * M7 Mahnwesen: dunning notice CRUD + issue lifecycle.
 * Status badges: Entwurf (draft) / Ausgestellt (issued).
 * Supports dunning for tenants (Mieter) and owners (Eigentümer).
 */

import { useListReturnState } from "../lib/listNavigation";
import { useEffect, useState, useCallback, useRef, useMemo } from "react";
import { Link, useSearchParams, useNavigate, useLocation } from "react-router-dom";
import {
  listDunningNotices,
  createDunningForTenant,
  createDunningForOwner,
  listTenantProfiles,
  listOwnerProfiles,
  listPersons,
  listLeases,
  listUnits,
  listProperties,
  listEconomicPlans,
} from "../api/endpoints";
import type {
  DunningNotice,
  DunningCreateTenant,
  DunningCreateOwner,
  TenantProfile,
  OwnerProfile,
  Person,
  LeaseRecord,
  Unit,
  Property,
  EconomicPlan,
} from "../api/types";
import { parseGermanAmount } from "../lib/germanAmount";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { DunningSettingsForm } from "../components/DunningSettingsForm";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { getOpenItemsContext, openItemsSessionKey } from "../lib/openItemsNavigation";
import "./DunningJourney.css";

const STATUS_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Alle Status" },
  { value: "draft", label: "Entwurf" },
  { value: "issued", label: "Ausgestellt" },
  { value: "cancelled", label: "Verworfen" },
];

const STATUS_LABELS: Record<string, string> = {
  draft: "Entwurf",
  issued: "Ausgestellt",
  cancelled: "Verworfen",
};

const STATUS_CSS: Record<string, string> = {
  draft: "badge--draft",
  issued: "badge--confirmed",
};

const LEVEL_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "Alle Stufen" },
  { value: "1", label: "Stufe 1 - Zahlungserinnerung" },
  { value: "2", label: "Stufe 2 - Mahnung" },
  { value: "3", label: "Stufe 3 - Letzte Mahnung" },
];

const LEVEL_LABELS: Record<number, string> = {
  1: "Zahlungserinnerung",
  2: "Mahnung",
  3: "Letzte Mahnung",
};

type RecipientType = "tenant" | "owner";

function makeEmptyTenantForm(): DunningCreateTenant {
  const currentYear = new Date().getFullYear();
  return {
    tenant_profile_id: "",
    lease_agreement_id: "",
    period_start: `${currentYear}-01-01`,
    period_end: `${currentYear}-12-31`,
    reference_date: null,
    grace_days: 0,
    override_fee: null,
  };
}

function makeEmptyOwnerForm(): DunningCreateOwner {
  const currentYear = new Date().getFullYear();
  return {
    unit_id: "",
    period_start: `${currentYear}-01-01`,
    period_end: `${currentYear}-12-31`,
    economic_plan_id: null,
    reference_date: null,
    grace_days: 0,
    override_fee: null,
  };
}

export function DunningNoticesPage() {
  const listReturnState = useListReturnState();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const sessionKey = openItemsSessionKey(session);
  const activeSession = useRef(sessionKey);
  useEffect(() => { activeSession.current = sessionKey; }, [sessionKey]);
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();
  const source = getOpenItemsContext(location.state, session);
  const creationHeading = useRef<HTMLHeadingElement>(null);
  const createButton = useRef<HTMLButtonElement>(null);
  const restoreCreateFocus = useRef(false);
  const [notices, setNotices] = useState<DunningNotice[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [ownerPropertyId, setOwnerPropertyId] = useState("");
  const requestId = useRef(0);
  const [listError, setListError] = useState<string | null>(null);
  const [economicPlans, setEconomicPlans] = useState<EconomicPlan[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [recipientType, setRecipientType] = useState<RecipientType>("tenant");
  const [tenantForm, setTenantForm] = useState<DunningCreateTenant>(makeEmptyTenantForm());
  const [ownerForm, setOwnerForm] = useState<DunningCreateOwner>(makeEmptyOwnerForm());
  const [scopeValid, setScopeValid] = useState(false);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const creationErrorRef = useRef<HTMLParagraphElement>(null);
  const creationFormOpen = showForm && canWrite;
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    if (error) creationErrorRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [error]);

  useEffect(() => {
    if (creationFormOpen) creationHeading.current?.focus();
    else if (restoreCreateFocus.current) {
      restoreCreateFocus.current = false;
      createButton.current?.focus();
    }
  }, [creationFormOpen]);

  const statusFilter = searchParams.get("status") ?? "";
  const levelFilter = searchParams.get("level") ?? "";

  // Handle pre-fill from OpenItemsPage shortcut
  useEffect(() => {
    const createType = searchParams.get("create");
    if (createType === "tenant" && canWrite) {
      const prefillTenant = searchParams.get("tenant_profile_id") ?? "";
      const prefillLease = searchParams.get("lease_agreement_id") ?? "";
      const prefillStart = searchParams.get("period_start") ?? makeEmptyTenantForm().period_start;
      const prefillEnd = searchParams.get("period_end") ?? makeEmptyTenantForm().period_end;
      setRecipientType("tenant");
      setTenantForm({
        ...makeEmptyTenantForm(),
        tenant_profile_id: prefillTenant,
        lease_agreement_id: prefillLease,
        accounting_scope_id: searchParams.get("accounting_scope_id"),
        period_start: prefillStart,
        period_end: prefillEnd,
      });
      setShowForm(true);
      // A linked selection can be reloaded until a draft is created or the user cancels.
      if (source) return;
      const next = new URLSearchParams(searchParams);
      next.delete("accounting_scope_id");
      next.delete("create");
      next.delete("tenant_profile_id");
      next.delete("lease_agreement_id");
      next.delete("period_start");
      next.delete("period_end");
      setSearchParams(next, { replace: true, state: location.state });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reload = useCallback(() => {
    const current = ++requestId.current;
    setLoading(true);
    setListError(null);
    setNotices([]);
    const params: Record<string, string | number | undefined> = {};
    if (statusFilter) params.status = statusFilter;
    if (levelFilter) params.level = parseInt(levelFilter, 10);

    Promise.all([
      listDunningNotices(params as Parameters<typeof listDunningNotices>[0]),
      listTenantProfiles(),
      listOwnerProfiles(),
      listPersons(),
      listLeases(),
      listEconomicPlans(),
      listUnits(),
      listProperties(),
    ])
      .then(([dn, tp, op, per, l, ep, u, props]) => {
        if (current !== requestId.current) return;
        setUnits(u);
        setProperties(props);
        setNotices(dn);
        setTenantProfiles(tp);
        setOwnerProfiles(op);
        setPersons(per);
        setLeases(l);
        setEconomicPlans(ep);
      })
      .catch((err) => {
        if (current !== requestId.current) return;
        if (err instanceof ApiError && err.status === 401) {
          setListError("Nicht authentifiziert. Bitte erneut anmelden.");
        } else {
          setListError(String(err));
        }
      })
      .finally(() => { if (current === requestId.current) setLoading(false); });
    return () => { requestId.current++; };
  }, [statusFilter, levelFilter]);

  useEffect(() => {
    return reload();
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

  function getPersonName(personId: string): string {
    const person = persons.find((p) => p.id === personId);
    if (!person) return "-";
    const parts = [person.first_name, person.last_name].filter(Boolean);
    return parts.length > 0 ? parts.join(" ") : "-";
  }

  function getRecipientName(notice: DunningNotice): string {
    if (notice.tenant_profile_id) {
      const tp = tenantProfiles.find((t) => t.id === notice.tenant_profile_id);
      return tp ? getPersonName(tp.person_id) : "-";
    }
    // A notice for a unit names all its owners together (#1127); a notice made per owner before it names the one.
    if (notice.unit_id) return notice.addressee ?? "-";
    if (notice.owner_profile_id) {
      const op = ownerProfiles.find((o) => o.id === notice.owner_profile_id);
      return op ? getPersonName(op.person_id) : "-";
    }
    return "-";
  }

  function getRecipientType(notice: DunningNotice): string {
    if (notice.tenant_profile_id) return "Mieter";
    if (notice.owner_profile_id || notice.unit_id) return "Eigentümer";
    return "-";
  }

  // Leases filtered by selected tenant
  const filteredLeases = tenantForm.tenant_profile_id
    ? leases.filter((l) => l.tenant_profile_id === tenantForm.tenant_profile_id)
    : leases;

  const selectedLease = leases.find(item => item.id === tenantForm.lease_agreement_id);
  const selectedTenant = tenantProfiles.find(item => item.id === tenantForm.tenant_profile_id);
  const selectedUnit = units.find(item => item.id === selectedLease?.unit_id);
  const tenantSelectionValid = !!selectedTenant && !!selectedLease && selectedLease.tenant_profile_id === selectedTenant.id && !!selectedUnit;
  const sourceMatches = source && recipientType === "tenant" && tenantForm.lease_agreement_id === source.leaseId &&
    tenantForm.tenant_profile_id === source.tenantId && tenantForm.period_start === source.periodStart && tenantForm.period_end === source.periodEnd &&
    (tenantForm.accounting_scope_id ?? null) === source.scopeId;

  const { leaseContexts, tenantContexts } = useMemo(() => {
    const unitById = new Map(units.map(unit => [unit.id, unit]));
    const propertyById = new Map(properties.map(property => [property.id, property]));
    const leaseContexts = new Map<string, string>();
    const tenantContexts = new Map<string, string[]>();
    for (const lease of leases) {
      const unit = unitById.get(lease.unit_id);
      const property = unit && propertyById.get(unit.property_id);
      const context = `${property?.name ?? "—"} · Einheit ${unit?.number ?? "—"}${unit?.location ? ` · ${unit.location}` : ""} · Vertrag ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : ""}`;
      leaseContexts.set(lease.id, context);
      const related = tenantContexts.get(lease.tenant_profile_id) ?? [];
      related.push(context);
      tenantContexts.set(lease.tenant_profile_id, related);
    }
    return { leaseContexts, tenantContexts };
  }, [leases, properties, units]);
  const tenantOption = (tp: TenantProfile) => {
    const related = tenantContexts.get(tp.id);
    return `${getPersonName(tp.person_id)}${related?.length ? ` · ${related.join(" / ")}` : ""}`;
  };
  const selectedPlan = economicPlans.find(item => item.id === ownerForm.economic_plan_id);
  const ownerProperty = selectedPlan?.property_id || ownerPropertyId;
  const ownerUnits = units
    .filter(item => item.property_id === ownerProperty)
    .sort((a, b) => a.number.localeCompare(b.number, "de", { numeric: true }));
  const creationProperty = recipientType === "tenant"
    ? selectedUnit?.property_id
    : ownerProperty || undefined;

  function openCreate() {
    if (!canWrite || savingRef.current) return;
    setTenantForm(makeEmptyTenantForm());
    setOwnerForm(makeEmptyOwnerForm());
    setOwnerPropertyId("");
    setRecipientType("tenant");
    setShowForm(true);
    setError(null);
  }

  function cancelCreate() {
    if (source) {
      navigate(-1);
      return;
    }
    restoreCreateFocus.current = true;
    setShowForm(false);
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canWrite || savingRef.current || !scopeValid || loading || (recipientType === "tenant" && !tenantSelectionValid) || (recipientType === "owner" && !ownerForm.economic_plan_id && (!ownerPropertyId || !ownerForm.accounting_scope_id))) return;
    const feeInput = (recipientType === "tenant" ? tenantForm : ownerForm).override_fee?.trim() ?? null;
    // Require a decimal comma for grouping; never read a dotted decimal as a larger fee.
    const override_fee = feeInput !== null && (feeInput.includes(",") || /^-?\d+(?:\.\d{1,2})?$/.test(feeInput))
      ? parseGermanAmount(feeInput) : null;
    if (feeInput != null && override_fee === null) {
      setError("Mahngebühr: Bitte einen Betrag wie 0,00 eingeben.");
      return;
    }
    savingRef.current = true;
    const submittedSession = sessionKey;
    setSaving(true);
    setError(null);
    try {
      let created: DunningNotice;
      if (recipientType === "tenant") {
        created = await createDunningForTenant({ ...tenantForm, override_fee });
      } else {
        created = await createDunningForOwner({ ...ownerForm, override_fee });
      }
      if (!mounted.current || activeSession.current !== submittedSession) return;
      setShowForm(false);
      const draftSelection = recipientType === "tenant" && selectedLease ? {
        noticeId: created.id, sessionKey, leaseId: selectedLease.id, tenantId: tenantForm.tenant_profile_id,
        scopeId: tenantForm.accounting_scope_id ?? null, periodStart: tenantForm.period_start, periodEnd: tenantForm.period_end,
        referenceDate: tenantForm.reference_date ?? null,
      } : undefined;
      navigate(`/mahnungen/${created.id}`, { replace: !!source, state: { openItems: sourceMatches ? source : undefined, draftSelection } });
    } catch (err) {
      if (!mounted.current || activeSession.current !== submittedSession) return;
      if (err instanceof ApiError) {
        // Handle "no overdue items" or other business errors gracefully
        if (err.status === 409 || err.status === 422 || err.status === 400) {
          setError(err.message);
        } else {
          setError(err.message);
        }
      } else {
        setError(String(err));
      }
    } finally {
      savingRef.current = false;
      if (mounted.current) setSaving(false);
    }
  }

  return (
    <div className="today dunning-journey">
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
        <h1 style={{ margin: 0 }}>Mahnungen</h1>
        {canWrite && !creationFormOpen && <button ref={createButton} className="btn btn--primary" disabled={saving} onClick={openCreate}>
          + Neue Mahnung
        </button>}
      </div>

      {(!source || !creationFormOpen) && <DunningSettingsForm key={sessionKey} editable={session?.role === "OWNER_ADMIN"} />}

      {/* Filters */}
      {(!source || !creationFormOpen) && <div
        style={{
          display: "flex",
          gap: "0.75rem",
          marginBottom: "1rem",
          flexWrap: "wrap",
        }}
      >
        <Select
          aria-label="Mahnstatus"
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
          aria-label="Mahnstufe"
          value={levelFilter}
          onChange={(e) => setFilter("level", e.target.value)}
          className="compact-filter"
        >
          {LEVEL_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      </div>}

      {source && creationFormOpen && listError && <p role="alert" className="error-text">Auswahl nicht verfügbar: {listError} <button className="btn" onClick={reload}>Erneut laden</button></p>}
      {error && (
        <p
          ref={creationFormOpen ? creationErrorRef : undefined}
          role={creationFormOpen ? "alert" : undefined}
          className={creationFormOpen ? "error-text scroll-mt-2" : "error-text"}
        >
          {error}
        </p>
      )}

      {creationFormOpen && (
        <div className="card" style={{ marginBottom: "1rem" }}>
          <h2 ref={creationHeading} tabIndex={-1}>Neue Mahnung anlegen</h2>
          {sourceMatches && <section className="card dunning-context" aria-label="Auswahl aus den offenen Posten">
            <h3>Auswahl aus den offenen Posten</h3>
            {selectedTenant && selectedLease && <p><strong>{getPersonName(selectedTenant.person_id)}</strong> · {leaseContexts.get(selectedLease.id)}</p>}
            <p>Zeitraum: {formatDate(source.periodStart)} – {formatDate(source.periodEnd)}</p>
            <p><strong>Zeitraumsaldo: {source.periodBalance}</strong></p>
            <p>Der Zeitraumsaldo enthält auch noch nicht fällige Beträge. Die Hauptforderung und mögliche Verzugszinsen werden beim Anlegen zum gewählten Stichtag ermittelt.</p>
            <p>Die Fälligkeit einzelner Posten können Sie im Mietkonto prüfen.</p>
          </section>}
          <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", marginBottom: "1rem" }}>
            Beim Anlegen werden die überfälligen Posten und gegebenenfalls Verzugszinsen ermittelt.
            Es entsteht ein Entwurf, der separat ausgegeben werden kann. Der E-Mail-Versand ist erst nach der Ausgabe möglich.
          </p>
          <form onSubmit={handleSubmit}>
            <fieldset disabled={saving} className="select-caption-grid form-grid" style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
            {/* Recipient type toggle */}
            <label>
              Empfängertyp *
              <Select
                required
                aria-label="Empfängertyp *"
                value={recipientType}
                onChange={(e) => {
                  setRecipientType(e.target.value as RecipientType);
                  setOwnerPropertyId("");
                  setTenantForm(makeEmptyTenantForm());
                  setOwnerForm(makeEmptyOwnerForm());
                }}
              >
                <option value="tenant">Mieter</option>
                <option value="owner">Eigentümer</option>
              </Select>
            </label>

            {recipientType === "tenant" ? (
              <>
                <div>
                  <label>
                    Mieter *
                    <Select
                      required
                      value={tenantForm.tenant_profile_id}
                      onChange={(e) =>
                        setTenantForm({
                          ...tenantForm,
                          tenant_profile_id: e.target.value,
                          lease_agreement_id: "",
                          accounting_scope_id: null,
                        })
                      }
                    >
                      <option value="">-- Mieter wählen --</option>
                      {tenantProfiles.map((tp) => (
                        <option key={tp.id} value={tp.id}>
                          {tenantOption(tp)}
                        </option>
                      ))}
                    </Select>
                  </label>
                  {selectedTenant && <p className="muted mt-1">{tenantOption(selectedTenant)}</p>}
                </div>
                <label>
                  Mietvertrag *
                  <Select
                    required
                    value={tenantForm.lease_agreement_id}
                    onChange={(e) =>
                      setTenantForm({ ...tenantForm, lease_agreement_id: e.target.value, accounting_scope_id: null })
                    }
                  >
                    <option value="">-- Mietvertrag wählen --</option>
                    {filteredLeases.map((l) => {
                      const tp = tenantProfiles.find((t) => t.id === l.tenant_profile_id);
                      const person = tp ? persons.find((p) => p.id === tp.person_id) : null;
                      const tenantName = person
                        ? [person.first_name, person.last_name].filter(Boolean).join(" ")
                        : "";
                      return (
                        <option key={l.id} value={l.id}>
                          {tenantName} · {leaseContexts.get(l.id)}
                        </option>
                      );
                    })}
                  </Select>
                </label>
                {selectedTenant && selectedLease && <p className="muted col-span-full">{getPersonName(selectedTenant.person_id)} · {leaseContexts.get(selectedLease.id)}</p>}
                <label>
                  Zeitraum von *
                  <input
                    type="date"
                    required
                    value={tenantForm.period_start}
                    onChange={(e) =>
                      setTenantForm({ ...tenantForm, period_start: e.target.value })
                    }
                  />
                </label>
                <label>
                  Zeitraum bis *
                  <input
                    type="date"
                    required
                    value={tenantForm.period_end}
                    onChange={(e) =>
                      setTenantForm({ ...tenantForm, period_end: e.target.value })
                    }
                  />
                </label>
                <label>
                  Stichtag
                  <input
                    type="date"
                    value={tenantForm.reference_date ?? ""}
                    onChange={(e) =>
                      setTenantForm({
                        ...tenantForm,
                        reference_date: e.target.value || null,
                      })
                    }
                  />
                </label>
                <label>
                  Karenzzeit (Tage)
                  <input
                    type="number"
                    min="0"
                    value={tenantForm.grace_days ?? 0}
                    onChange={(e) =>
                      setTenantForm({
                        ...tenantForm,
                        grace_days: parseInt(e.target.value, 10) || 0,
                      })
                    }
                  />
                </label>
                <label>
                  Mahngebühr (Override)
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="Standard je Stufe"
                    value={tenantForm.override_fee ?? ""}
                    onChange={(e) =>
                      setTenantForm({
                        ...tenantForm,
                        override_fee: e.target.value || null,
                      })
                    }
                  />
                </label>
              </>
            ) : (
              <>
                <label>
                  WEG-Objekt *
                  <Select aria-label="WEG-Objekt *" value={ownerProperty}
                    onChange={e => {
                      setOwnerPropertyId(e.target.value);
                      setOwnerForm({ ...ownerForm, unit_id: "", economic_plan_id: null, accounting_scope_id: null });
                      setScopeValid(false);
                    }}>
                    <option value="">-- WEG-Objekt wählen --</option>
                    {properties.filter(p => p.management_type === "WEG" || p.management_type === "MISCH").map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </Select>
                </label>
                <label>
                  Einheit *
                  <Select
                    required
                    aria-label="Einheit *"
                    disabled={!ownerProperty}
                    value={ownerForm.unit_id}
                    onChange={(e) =>
                      setOwnerForm({ ...ownerForm, unit_id: e.target.value, accounting_scope_id: null })
                    }
                  >
                    <option value="">-- Einheit wählen --</option>
                    {ownerUnits.map((unit) => (
                      <option key={unit.id} value={unit.id}>
                        Einheit {unit.number}{unit.location ? ` · ${unit.location}` : ""}
                      </option>
                    ))}
                  </Select>
                </label>
                <label>
                  Zeitraum von *
                  <input
                    type="date"
                    required
                    value={ownerForm.period_start}
                    onChange={(e) =>
                      setOwnerForm({ ...ownerForm, period_start: e.target.value })
                    }
                  />
                </label>
                <label>
                  Zeitraum bis *
                  <input
                    type="date"
                    required
                    value={ownerForm.period_end}
                    onChange={(e) =>
                      setOwnerForm({ ...ownerForm, period_end: e.target.value })
                    }
                  />
                </label>
                <label>
                  Wirtschaftsplan
                  <Select
                    value={ownerForm.economic_plan_id ?? ""}
                    onChange={(e) =>
                      setOwnerForm({
                        ...ownerForm,
                        economic_plan_id: e.target.value || null,
                        accounting_scope_id: null,
                      })
                    }
                  >
                    <option value="">Ohne Wirtschaftsplan (Sonderumlagen)</option>
                    {economicPlans.filter(ep => !ownerPropertyId || ep.property_id === ownerPropertyId).map((ep) => (
                      <option key={ep.id} value={ep.id}>
                        {ep.plan_year} ({formatDate(ep.period_start)} - {formatDate(ep.period_end)})
                      </option>
                    ))}
                  </Select>
                </label>
                <label>
                  Stichtag
                  <input
                    type="date"
                    value={ownerForm.reference_date ?? ""}
                    onChange={(e) =>
                      setOwnerForm({
                        ...ownerForm,
                        reference_date: e.target.value || null,
                      })
                    }
                  />
                </label>
                <label>
                  Karenzzeit (Tage)
                  <input
                    type="number"
                    min="0"
                    value={ownerForm.grace_days ?? 0}
                    onChange={(e) =>
                      setOwnerForm({
                        ...ownerForm,
                        grace_days: parseInt(e.target.value, 10) || 0,
                      })
                    }
                  />
                </label>
                <label>
                  Mahngebühr (Override)
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="Standard je Stufe"
                    value={ownerForm.override_fee ?? ""}
                    onChange={(e) =>
                      setOwnerForm({
                        ...ownerForm,
                        override_fee: e.target.value || null,
                      })
                    }
                  />
                </label>
              </>
            )}

            <AccountingScopeSelector key={`${recipientType}-${tenantForm.lease_agreement_id}-${ownerForm.unit_id}-${ownerForm.economic_plan_id}-${ownerPropertyId}`}
              onValidityChange={setScopeValid} propertyId={creationProperty} kind={recipientType === "tenant" ? "MIET" : "WEG"}
              value={recipientType === "tenant" ? tenantForm.accounting_scope_id : ownerForm.accounting_scope_id}
              onChange={accounting_scope_id => recipientType === "tenant"
                ? setTenantForm({ ...tenantForm, accounting_scope_id }) : setOwnerForm({ ...ownerForm, accounting_scope_id })} />
            <p className="muted">Für bereits zugeordnete Zahlungen einen Abrechnungskreis wählen. Fällige Sonderumlagen können im WEG-Abrechnungskreis auch ohne Wirtschaftsplan gemahnt werden.</p>
            <div className="form-actions">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={saving || loading || !scopeValid || (recipientType === "tenant" && !tenantSelectionValid) || (recipientType === "owner" && !ownerForm.economic_plan_id && (!ownerPropertyId || !ownerForm.accounting_scope_id))}
              >
                {saving ? "Anlegen…" : "Entwurf anlegen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={cancelCreate}
              >
                Abbrechen
              </button>
            </div>
            </fieldset>
          </form>
        </div>
      )}

      {(!source || !creationFormOpen) && (loading ? (
        <p>Lade…</p>
      ) : listError ? (
        <p role="alert" className="error-text">Mahnungen nicht verfügbar: {listError} <button className="btn" onClick={reload}>Erneut laden</button></p>
      ) : notices.length === 0 ? (
        <p className="empty-hint">Keine Mahnungen vorhanden.</p>
      ) : (
        <div className="card">
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Datum</th>
                  <th>Empfänger</th>
                  <th>Typ</th>
                  <th>Stufe</th>
                  <th style={{ textAlign: "right" }}>Hauptforderung</th>
                  <th style={{ textAlign: "right" }}>Gebühr</th>
                  <th style={{ textAlign: "right" }}>Gesamt</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {notices.map((n) => (
                  <tr key={n.id}>
                    <td>{formatDate(n.issue_date)}</td>
                    <td>{getRecipientName(n)}</td>
                    <td style={{ fontSize: "0.85rem" }}>{getRecipientType(n)}</td>
                    <td>
                      Stufe {n.level}
                      <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                        {LEVEL_LABELS[n.level] ?? ""}
                      </div>
                    </td>
                    <td
                      style={{
                        textAlign: "right",
                        fontFamily: "var(--mono)",
                      }}
                    >
                      {formatMoney(centsFromDecimal(n.principal_amount))}
                    </td>
                    <td
                      style={{
                        textAlign: "right",
                        fontFamily: "var(--mono)",
                      }}
                    >
                      {formatMoney(centsFromDecimal(n.fee_amount))}
                    </td>
                    <td
                      style={{
                        textAlign: "right",
                        fontFamily: "var(--mono)",
                        fontWeight: 600,
                      }}
                    >
                      {formatMoney(centsFromDecimal(n.total_amount))}
                    </td>
                    <td>
                      <span className={`badge ${STATUS_CSS[n.status] ?? ""}`}>
                        {STATUS_LABELS[n.status] ?? n.status}
                      </span>
                    </td>
                    <td>
                      <Link
                        to={`/mahnungen/${n.id}`} state={listReturnState}
                        className="btn btn--small"
                      >
                        Details
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
}
