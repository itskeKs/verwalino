import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
/**
 * Mietkonto page -- Soll/Ist/Saldo + offene Posten per lease or unit.
 *
 * M6 Mietkonto: select a lease or a unit (its Hausgeld account, one claim whoever owes it, #1125), date range,
 * then view the account statement. Only the due balance is labelled as arrears.
 */

import { useEffect, useState, useCallback, useContext, useRef } from "react";
import { Link, useLocation } from "react-router-dom";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import {
  listLeases,
  listTenantProfiles,
  listOwnerProfiles,
  listPersons,
  listUnits,
  listProperties,
  leaseStatement,
  unitStatement,
  listEconomicPlans,
} from "../api/endpoints";
import type {
  LeaseRecord,
  TenantProfile,
  OwnerProfile,
  Person,
  Unit,
  Property,
  UnitMietkontoResult,
  TenantMietkontoResult,
  EconomicPlan,
} from "../api/types";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { ApiError } from "../api/client";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";
import { AuthCtx } from "../auth/useAuth";
import { getOpenItemsContext } from "../lib/openItemsNavigation";
import "./DunningJourney.css";
import { OpenItemsBackLink } from "../components/OpenItemsBackLink";
import { HAUSGELD_DUE_DATE_RULE, hausgeldDueDayLabel, regularHausgeldDueDate } from "../lib/hausgeldDueDate";

type ViewMode = "lease" | "unit";
type StatementItem = (UnitMietkontoResult | TenantMietkontoResult)["open_items"][number];

export function MietkontoPage() {
  const auth = useContext(AuthCtx);
  const location = useLocation();
  const source = getOpenItemsContext(location.state, auth?.session);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [ownerProfiles, setOwnerProfiles] = useState<OwnerProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [economicPlans, setEconomicPlans] = useState<EconomicPlan[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Selection
  const [viewMode, setViewMode] = useState<ViewMode>("lease");
  const [selectedLeaseId, setSelectedLeaseId] = useState(source?.leaseId ?? "");
  const [selectedUnitId, setSelectedUnitId] = useState("");
  const [selectedPlanId, setSelectedPlanId] = useState("");
  const [scopeId, setScopeId] = useState<string | null>(source?.scopeId ?? null);
  const selectedUnit = units.find(unit => unit.id === selectedUnitId);
  const scopePropertyId = viewMode === "lease"
    ? units.find(unit => unit.id === leases.find(lease => lease.id === selectedLeaseId)?.unit_id)?.property_id
    : selectedUnit?.property_id;
  const selectedPlan = viewMode === "unit" ? economicPlans.find(plan => plan.id === selectedPlanId) : undefined;
  const currentYear = new Date().getFullYear();
  const [periodStart, setPeriodStart] = useState(source?.periodStart ?? `${currentYear}-01-01`);
  const [periodEnd, setPeriodEnd] = useState(source?.periodEnd ?? `${currentYear}-12-31`);
  const [asOf, setAsOf] = useState(() => {
    const today = new Date();
    return `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  });

  // Result, and the period it was read for (the header names the owners relative to it)
  const [result, setResult] = useState<UnitMietkontoResult | TenantMietkontoResult | null>(null);
  const [resultPeriod, setResultPeriod] = useState<[string, string]>(["", ""]);
  const [querying, setQuerying] = useState(false);

  const loadLookups = useCallback(() => {
    setLoading(true);
    setError(null);
    Promise.all([
      listLeases(),
      listTenantProfiles(),
      listOwnerProfiles(),
      listPersons(),
      listUnits(),
      listProperties(),
      listEconomicPlans(),
    ])
      .then(([l, tp, op, per, u, prop, ep]) => {
        setLeases(l);
        setTenantProfiles(tp);
        setOwnerProfiles(op);
        setPersons(per);
        setUnits(u);
        setProperties(prop);
        setEconomicPlans(ep);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(String(err));
        }
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    loadLookups();
  }, [loadLookups]);

  useEffect(() => { if (!loading && source) headingRef.current?.focus(); }, [loading, source]);

  function getPersonName(personId: string): string {
    const person = persons.find((p) => p.id === personId);
    if (!person) return "—";
    const parts = [person.first_name, person.last_name].filter(Boolean);
    return parts.length > 0 ? parts.join(" ") : "—";
  }

  function getLeaseLabel(lease: LeaseRecord): string {
    const tp = tenantProfiles.find((t) => t.id === lease.tenant_profile_id);
    const name = tp ? getPersonName(tp.person_id) : "?";
    const unit = units.find((u) => u.id === lease.unit_id);
    const unitLabel = unit ? `${unit.number}` : "";
    const prop = unit ? properties.find((p) => p.id === unit.property_id) : null;
    const propName = prop ? `${prop.name} / ` : "";
    return `${propName}${unitLabel} - ${name} (ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : ""})`;
  }

  function getOwnerName(ownerProfileId: string): string {
    const profile = ownerProfiles.find((op) => op.id === ownerProfileId);
    return profile ? getPersonName(profile.person_id) : "—";
  }

  // The units whose Hausgeld account exists: the units of WEG objects, listed as "<WEG-Objekt> · Einheit <Nummer>".
  const wegUnits = units
    .map((unit) => ({ unit, property: properties.find((p) => p.id === unit.property_id) }))
    .filter(({ property }) => property !== undefined && (property.management_type === "WEG" || property.management_type === "MISCH"))
    .sort((a, b) => (a.property!.name.localeCompare(b.property!.name, "de") || a.unit.number.localeCompare(b.unit.number, "de", { numeric: true })));

  // "Eigentümer im Zeitraum: Bernd Brandt (bis 30.06.2026), Carla Brandt" -- dates only where the owners change.
  function ownersLine(owners: UnitMietkontoResult["owners"]): string {
    const [start, end] = resultPeriod;
    if (owners.length === 0) return "Eigentümer im Zeitraum: keiner eingetragen";
    const byDateThenName = [...owners].sort((a, b) => a.valid_from.localeCompare(b.valid_from)
      || getOwnerName(a.owner_profile_id).localeCompare(getOwnerName(b.owner_profile_id), "de"));
    return "Eigentümer im Zeitraum: " + byDateThenName.map((owner) => {
      const dates = [
        owner.valid_from > start ? `ab ${formatDate(owner.valid_from)}` : null,
        owner.valid_to !== null && owner.valid_to < end ? `bis ${formatDate(owner.valid_to)}` : null,
      ].filter(Boolean).join(" ");
      return dates ? `${getOwnerName(owner.owner_profile_id)} (${dates})` : getOwnerName(owner.owner_profile_id);
    }).join(", ");
  }

  // A claim whose due date falls in a gap of the ownership history has unknown debtors, not none.
  function ownerUnknown(item: StatementItem): boolean {
    if (!result || !("owners" in result) || !("due_date" in item) || !item.due_date) return false;
    const due = item.due_date;
    return !result.owners.some((owner) => owner.valid_from <= due && (owner.valid_to === null || due <= owner.valid_to));
  }

  async function handleQuery() {
    if (viewMode === "lease" && !selectedLeaseId) return;
    if (viewMode === "unit" && !selectedUnitId) return;
    if (!periodStart || !periodEnd) return;
    if (!asOf) return;

    setQuerying(true);
    setError(null);
    setResult(null);
    try {
      if (viewMode === "lease") {
        const r = await leaseStatement(selectedLeaseId, periodStart, periodEnd, scopeId || undefined, asOf);
        setResult(r);
      } else {
        const r = await unitStatement(
          selectedUnitId,
          periodStart,
          periodEnd,
          selectedPlanId || undefined,
          scopeId || undefined,
          asOf,
        );
        setResult(r);
      }
      setResultPeriod([periodStart, periodEnd]);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      setQuerying(false);
    }
  }

  function balanceColor(balance: string): string | undefined {
    const val = parseFloat(balance);
    if (val > 0) return "#b71c1c"; // Soll - Ist > 0: Rückstand
    if (val < 0) return "#2e7d32"; // Guthaben
    return undefined;
  }

  function openAmountColor(amount: string): string | undefined {
    const val = parseFloat(amount);
    if (val > 0) return "#b71c1c"; // open debt = red
    if (val < 0) return "#2e7d32"; // overpayment = green
    return undefined;
  }

  // The line under a Hausgeld row whose due date moved off the plan's due day (a levy has a date of its own).
  function movedNote(item: StatementItem) {
    if (!selectedPlan || !("due_date" in item) || !item.due_date) return null;
    if (item.payment_type !== "HAUSGELD_VORSCHUSS" || !item.period_year || !item.period_month) return null;
    const regular = regularHausgeldDueDate(item.period_year, item.period_month, selectedPlan.monthly_due_day);
    return regular === item.due_date ? null : (
      <span className="block text-xs text-muted-foreground">
        Verschoben vom {formatDate(regular)}
      </span>
    );
  }

  // What a unit account without a plan shows: no Hausgeld-Soll, and the payments of the unit's property that are credited to it.
  const noPlanNote = viewMode === "unit" && !selectedPlanId && (
    <p className="muted col-span-full">
      Ohne Wirtschaftsplan wird kein Hausgeld-Soll gezeigt, nur Sonderumlagen. „Hausgeld buchen“ bucht Zahlungen, nicht das Soll.{" "}
      Als Ist zählen die Zahlungen der Eigentümer des Objekts, soweit sie dieser Einheit zugerechnet werden.
    </p>
  );

  if (loading) return <p>Lade…</p>;

  return (
    <div className="today dunning-journey">
      {source && <p><OpenItemsBackLink source={source} /></p>}
      <h1 ref={headingRef} tabIndex={-1}>Mietkonto</h1>

      {error && <p className="error-text">{error}</p>}

      {/* Selection form */}
      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Kontoauszug abrufen</h2>
        <fieldset disabled={querying} className="select-caption-grid form-grid [&>*]:min-w-0 [&_input]:min-w-0 [&_.ui-select]:min-w-0" style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }} onChangeCapture={event => {
          if ((event.target as Element).closest(".ui-date-calendar")) return;
          setResult(null);
          setError(null);
        }}>
          <label>
            Ansicht
            <Select
              aria-label="Ansicht"
              value={viewMode}
              onChange={(e) => {
                setViewMode(e.target.value as ViewMode);
                setResult(null);
                setScopeId(null);
              }}
            >
              <option value="lease">Mietvertrag (Mieter)</option>
              <option value="unit">Einheit (Hausgeld)</option>
            </Select>
          </label>

          {viewMode === "lease" ? (
            <label>
              <span id="statement-lease-label">Mietvertrag *</span>
              <Select
                aria-labelledby="statement-lease-label"
                required
                value={selectedLeaseId}
                onChange={(e) => { setSelectedLeaseId(e.target.value); setScopeId(null); }}
              >
                <option value="">-- Mietvertrag wählen --</option>
                {leases.map((l) => (
                  <option key={l.id} value={l.id}>
                    {getLeaseLabel(l)}
                  </option>
                ))}
              </Select>
            </label>
          ) : (
            <>
              <label>
                Einheit *
                <Select
                  required
                  aria-label="Einheit *"
                  value={selectedUnitId}
                  onChange={(e) => {
                    const unit = units.find((u) => u.id === e.target.value);
                    setSelectedUnitId(e.target.value);
                    // A plan of another WEG-Objekt does not belong to the unit.
                    if (unit && selectedPlan && selectedPlan.property_id !== unit.property_id) setSelectedPlanId("");
                    setScopeId(null);
                  }}
                >
                  <option value="">-- Einheit wählen --</option>
                  {wegUnits.map(({ unit, property }) => (
                    <option key={unit.id} value={unit.id}>
                      {property!.name} · Einheit {unit.number}
                    </option>
                  ))}
                </Select>
              </label>
              <label>
                Wirtschaftsplan (für Soll)
                <Select
                  value={selectedPlanId}
                  onChange={(e) => { setSelectedPlanId(e.target.value); setScopeId(null); }}
                >
                  <option value="">Ohne Wirtschaftsplan (nur Sonderumlagen und Ist)</option>
                  {economicPlans
                    .filter((ep) => ep.status === "finalized" && (!selectedUnit || ep.property_id === selectedUnit.property_id))
                    .map((ep) => {
                      const prop = properties.find((p) => p.id === ep.property_id);
                      return (
                        <option key={ep.id} value={ep.id}>
                          {prop?.name ?? ""} - {ep.plan_year}
                        </option>
                      );
                    })}
                </Select>
              </label>
            </>
          )}

          <AccountingScopeSelector key={`${viewMode}:${selectedLeaseId}:${selectedUnitId}:${selectedPlanId}`}
            propertyId={scopePropertyId} kind={viewMode === "lease" ? "MIET" : "WEG"}
            capability="read" value={scopeId} onChange={setScopeId} />
          {viewMode === "unit" && selectedPlanId && <p className="muted">Ohne Auswahl wird der Abrechnungskreis des Wirtschaftsplans verwendet.</p>}
          {selectedPlan && <p className="muted col-span-full">{hausgeldDueDayLabel(selectedPlan.monthly_due_day)}. {HAUSGELD_DUE_DATE_RULE}</p>}
          {!result && noPlanNote}
          <label>
            Zeitraum von *
            <DateField
              required
              value={periodStart}
              onChange={(e) => setPeriodStart(e.target.value)}
            />
          </label>
          <label>
            Zeitraum bis *
            <DateField
              required
              value={periodEnd}
              onChange={(e) => setPeriodEnd(e.target.value)}
            />
          </label>

          <label>
            Fällig am *
            <DateField required value={asOf} onChange={(e) => setAsOf(e.target.value)} />
          </label>

          <div className="form-actions">
            <button
              className="btn btn--primary"
              onClick={handleQuery}
              disabled={querying}
            >
              {querying ? "Laden…" : "Abrufen"}
            </button>
          </div>
        </fieldset>
      </div>

      {/* Result */}
      {result && (
        <div className="card">
          <h2>Kontoauszug</h2>
          {"owners" in result && <p className="mb-3">{ownersLine(result.owners)}</p>}
          {noPlanNote && <div className="mb-3">{noPlanNote}</div>}

          {/* Summary */}
          <table className="info-table" style={{ marginBottom: "1.25rem" }}>
            <tbody>
              <tr>
                <td>Soll gesamt</td>
                <td style={{ fontFamily: "var(--mono)" }}>
                  {formatMoney(centsFromDecimal(result.soll_total))}
                </td>
              </tr>
              <tr>
                <td>Ist gesamt</td>
                <td style={{ fontFamily: "var(--mono)" }}>
                  {formatMoney(centsFromDecimal(result.ist_total))}
                </td>
              </tr>
              {"other_scope_ist" in result && result.other_scope_ist !== null && (
                <tr>
                  <td>davon Zahlungen aus anderen Abrechnungskreisen</td>
                  <td style={{ fontFamily: "var(--mono)" }}>
                    {formatMoney(centsFromDecimal(result.other_scope_ist))}
                  </td>
                </tr>
              )}
              <tr>
                <td>
                  <strong>Saldo</strong>
                </td>
                <td
                  style={{
                    fontFamily: "var(--mono)",
                    fontWeight: 700,
                    fontSize: "1.05rem",
                    color: parseFloat(result.balance) > 0 ? undefined : balanceColor(result.balance),
                  }}
                >
                  {formatMoney(centsFromDecimal(result.balance))}
                  {parseFloat(result.balance) < 0 && " (Guthaben)"}
                </td>
              </tr>
              {"due_balance" in result && <>
                <tr>
                  <td>davon fällig</td>
                  <td className={parseFloat(result.due_balance) > 0 ? "text-destructive" : parseFloat(result.due_balance) < 0 ? "text-emerald-700" : undefined}
                    style={{ fontFamily: "var(--mono)" }}>
                    {formatMoney(centsFromDecimal(result.due_balance))}
                    {parseFloat(result.due_balance) > 0 && " (Rückstand)"}
                    {parseFloat(result.due_balance) < 0 && " (Guthaben)"}
                  </td>
                </tr>
                <tr>
                  <td>noch nicht fällig</td>
                  <td style={{ fontFamily: "var(--mono)" }}>{formatMoney(centsFromDecimal(result.not_yet_due_balance))}</td>
                </tr>
              </>}
            </tbody>
          </table>

          {/* Open items detail */}
          <h3>Offene Posten je Periode/Typ</h3>
          {result.open_items.length === 0 ? (
            <p className="empty-hint">Keine Posten in diesem Zeitraum.</p>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Periode</th>
                    <th>Typ</th>
                    <th style={{ textAlign: "right" }}>Soll</th>
                    <th style={{ textAlign: "right" }}>Ist</th>
                    <th style={{ textAlign: "right" }}>Offen</th>
                  </tr>
                </thead>
                <tbody>
                  {result.open_items.map((item, idx) => (
                    <tr key={idx}>
                      <td>
                        <span>{item.period_year
                          ? `${item.period_year}${item.period_month ? "/" + String(item.period_month).padStart(2, "0") : ""}`
                          : "—"}</span>
                        {"is_due" in item && <span className="block text-xs text-muted-foreground">
                          {Number(item.open_amount) === 0 ? "ausgeglichen" : item.is_due ? "fällig" : "noch nicht fällig"}
                        </span>}
                        {"due_date" in item && item.due_date && <span className="block text-xs text-muted-foreground">
                          Fällig am {formatDate(item.due_date)}
                        </span>}
                        {movedNote(item)}
                        {ownerUnknown(item) && <span className="block text-xs text-muted-foreground">
                          Eigentümer unbekannt
                        </span>}
                      </td>
                      <td>
                        {"combined_advance" in item && item.combined_advance
                          ? "Betriebskosten-Vorauszahlung inkl. Heizkosten"
                          : PAYMENT_TYPE_LABELS[item.payment_type] ?? item.payment_type}
                      </td>
                      <td style={{ textAlign: "right", fontFamily: "var(--mono)" }}>
                        {formatMoney(centsFromDecimal(item.soll))}
                      </td>
                      <td style={{ textAlign: "right", fontFamily: "var(--mono)" }}>
                        {formatMoney(centsFromDecimal(item.ist))}
                      </td>
                      <td
                        style={{
                          textAlign: "right",
                          fontFamily: "var(--mono)",
                          fontWeight: 600,
                          color: parseFloat(item.open_amount) > 0 ? undefined : openAmountColor(item.open_amount),
                        }}
                      >
                        {formatMoney(centsFromDecimal(item.open_amount))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {"dunning_notices" in result && result.dunning_notices.length > 0 && (
            <section className="mt-4">
              <h3>Ausgestellte Mahnungen</h3>
              <p className="muted">Gebühren und Verzugszinsen dienen hier der Information. Soll, Ist und Saldo bleiben davon unberührt.</p>
              <div className="overflow-x-auto"><table className="data-table [&_th]:!px-1.5 [&_td]:!px-1.5">
                <thead><tr><th>Mahnung</th><th>Mahngebühr</th><th>Verzugszinsen</th></tr></thead>
                <tbody>{result.dunning_notices.map(notice => (
                  <tr key={notice.id}>
                    <td><Link to={`/mahnungen/${notice.id}`}>{formatDate(notice.issue_date)}<br />Stufe {notice.level}</Link></td>
                    <td className="whitespace-nowrap">{formatMoney(centsFromDecimal(notice.fee_amount))}</td>
                    <td className="whitespace-nowrap">{formatMoney(centsFromDecimal(notice.interest_amount))}</td>
                  </tr>
                ))}</tbody>
              </table></div>
            </section>
          )}
          {"dunning_notices" in result && scopeId === null && (
            <p className="muted mt-4">
              Ältere Mahnungen ohne Vertragszuordnung finden Sie unter <Link to="/mahnungen" className="underline">Mahnungen</Link>.
            </p>
          )}
        </div>
      )}
    </div>
  );
}
