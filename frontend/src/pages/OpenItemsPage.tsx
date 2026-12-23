import { DateField } from "../components/ui/date-field";
/**
 * Open items page -- overview of offene Posten across all leases.
 *
 * Loads one complete scoped result and displays a summary per tenant/lease.
 * Rückstand (debt) highlighted in red, Guthaben in green.
 */

import { useEffect, useState, useCallback, useContext, useRef, type MouseEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  listLeases,
  listTenantProfiles,
  listPersons,
  listUnits,
  listProperties,
  allLeaseOpenItems,
} from "../api/endpoints";
import type {
  LeaseRecord,
  TenantProfile,
  Person,
  Unit,
  Property,
  OpenItem,
} from "../api/types";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { api, ApiError } from "../api/client";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { AuthCtx } from "../auth/useAuth";
import { DunningBatch } from "../components/DunningBatch";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";
import { getOpenItemsContext, getOpenItemsQuery, openItemsActionId, openItemsSessionKey, type OpenItemsContext } from "../lib/openItemsNavigation";
import "./DunningJourney.css";

interface LeaseOpenItems {
  lease: LeaseRecord;
  items: OpenItem[];
  totalOpen: bigint;
}

export function OpenItemsPage() {
  const auth = useContext(AuthCtx);
  const session = auth?.session;
  const sessionKey = openItemsSessionKey(session);
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const location = useLocation();
  const navigate = useNavigate();
  const restored = getOpenItemsQuery(location.state, session);
  const restoreQuery = useRef(!!restored);
  const restoreFocus = useRef(getOpenItemsContext(location.state, session));
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const [leases, setLeases] = useState<LeaseRecord[]>([]);
  const [tenantProfiles, setTenantProfiles] = useState<TenantProfile[]>([]);
  const [persons, setPersons] = useState<Person[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const currentYear = new Date().getFullYear();
  const [periodStart, setPeriodStart] = useState(restored?.periodStart ?? `${currentYear}-01-01`);
  const [periodEnd, setPeriodEnd] = useState(restored?.periodEnd ?? `${currentYear}-12-31`);

  const [results, setResults] = useState<LeaseOpenItems[] | null>(null);
  const [scopeId, setScopeId] = useState<string | null>(restored?.scopeId ?? null);
  const [querying, setQuerying] = useState(false);
  const [prepareScope, setPrepareScope] = useState<{ id: string; sessionKey: string; allowed: boolean } | null>(null);

  // A read grant alone does not offer a write action for the selected accounting scope.
  useEffect(() => {
    if (!scopeId || !canWrite) return;
    let current = true;
    api.get<{ id: string }>(`/api/accounting-scopes/${encodeURIComponent(scopeId)}?capability=prepare`)
      .then(scope => { if (current) setPrepareScope({ id: scopeId, sessionKey, allowed: scope.id === scopeId }); })
      .catch(() => { if (current) setPrepareScope({ id: scopeId, sessionKey, allowed: false }); });
    return () => { current = false; };
  }, [scopeId, canWrite, sessionKey]);
  const canPrepare = canWrite && (!scopeId || prepareScope?.id === scopeId && prepareScope.sessionKey === sessionKey && prepareScope.allowed);

  const loadLookups = useCallback(() => {
    setLoading(true);
    setError(null);
    Promise.all([
      listLeases(),
      listTenantProfiles(),
      listPersons(),
      listUnits(),
      listProperties(),
    ])
      .then(([l, tp, per, u, prop]) => {
        setLeases(l);
        setTenantProfiles(tp);
        setPersons(per);
        setUnits(u);
        setProperties(prop);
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

  function getPersonName(personId: string): string {
    const person = persons.find((p) => p.id === personId);
    if (!person) return "—";
    const parts = [person.first_name, person.last_name].filter(Boolean);
    return parts.length > 0 ? parts.join(" ") : "—";
  }

  function getTenantName(tenantProfileId: string): string {
    const tp = tenantProfiles.find((t) => t.id === tenantProfileId);
    return tp ? getPersonName(tp.person_id) : "—";
  }

  function getUnitLabel(unitId: string): string {
    const unit = units.find((u) => u.id === unitId);
    return unit ? unit.number : unitId.slice(0, 8);
  }

  function getPropertyName(unitId: string): string {
    const unit = units.find((u) => u.id === unitId);
    if (!unit) return "";
    const prop = properties.find((p) => p.id === unit.property_id);
    return prop ? prop.name : "";
  }

  const handleLoadAll = useCallback(async () => {
    if (!periodStart || !periodEnd) return;
    setQuerying(true);
    setError(null);
    setResults(null);
    try {
      const response = await allLeaseOpenItems(periodStart, periodEnd, scopeId || undefined);
      const allResults = response.map(row => {
        const lease = leases.find(candidate => candidate.id === row.lease_agreement_id);
        if (!lease) throw new Error("Mietvertragsdaten haben sich geändert. Bitte Seite neu laden.");
        return { lease, items: row.items, totalOpen: row.items.reduce((sum, item) => sum + centsFromDecimal(item.open_amount), 0n) };
      });
      // Sort by total open amount (largest debt first)
      allResults.sort((a, b) => (b.totalOpen > a.totalOpen ? 1 : b.totalOpen < a.totalOpen ? -1 : 0));
      if (!mounted.current) return;
      setResults(allResults);
      return true;
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(String(err));
      }
    } finally {
      setQuerying(false);
    }
  }, [leases, periodStart, periodEnd, scopeId]);

  async function loadAndRemember() {
    if (await handleLoadAll()) {
      // A manual load replaces the previous row selection only after it succeeds.
      navigate(location.pathname, { replace: true, state: { openItems: { sessionKey, periodStart, periodEnd, scopeId } } });
    }
  }

  useEffect(() => {
    if (loading || !restoreQuery.current) return;
    restoreQuery.current = false;
    if (!error) void handleLoadAll();
  }, [loading, error, handleLoadAll]);

  useEffect(() => {
    if (querying || !results || !restoreFocus.current) return;
    const context = restoreFocus.current;
    // Wait for the scoped write check before restoring focus to a preparation link.
    if (context.focus === "draft" && scopeId && canWrite && (prepareScope?.id !== scopeId || prepareScope.sessionKey !== sessionKey)) return;
    restoreFocus.current = undefined;
    (document.getElementById(openItemsActionId(context)) ?? document.getElementById(openItemsActionId({ ...context, focus: "account" })) ?? headingRef.current)?.focus();
  }, [results, querying, scopeId, canWrite, sessionKey, prepareScope]);

  function rowContext(row: LeaseOpenItems, focus: OpenItemsContext["focus"]): OpenItemsContext {
    return { sessionKey, leaseId: row.lease.id, tenantId: row.lease.tenant_profile_id,
      periodStart, periodEnd, scopeId, periodBalance: formatMoney(row.totalOpen), focus };
  }

  function rememberReturn(event: MouseEvent<HTMLAnchorElement>, context: OpenItemsContext) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    navigate(location.pathname, { replace: true, state: { openItems: context } });
  }

  if (loading) return <p>Lade…</p>;

  return (
    <div className="today dunning-journey">
      <h1 ref={headingRef} tabIndex={-1}>Offene Posten</h1>

      {error && <p role="alert" className="error-text">{error}</p>}

      {/* Period selection */}
      <div className="card" style={{ marginBottom: "1.5rem" }}>
        <h2>Zeitraum wählen</h2>
        <fieldset disabled={querying} className="form-grid select-caption-grid" style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }} onChangeCapture={() => { restoreQuery.current = false; restoreFocus.current = undefined; setResults(null); setError(null); }}>
          <AccountingScopeSelector kind="MIET" capability="read" value={scopeId} onChange={id => { setPrepareScope(null); setScopeId(id); }} />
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
          <div className="form-actions">
            <button
              className="btn btn--primary"
              onClick={loadAndRemember}
              disabled={querying}
            >
              {querying ? "Laden…" : "Offene Posten laden"}
            </button>
          </div>
        </fieldset>
      </div>

      {auth && <DunningBatch periodStart={periodStart} periodEnd={periodEnd} properties={properties} />}

      {/* Results */}
      {results !== null && <p className="muted my-4">Zeitraum: {formatDate(periodStart)} – {formatDate(periodEnd)}. Der Zeitraumsaldo umfasst auch noch nicht fällige Beträge. Fälligkeit und Rückstand können Sie im Mietkonto prüfen.</p>}
      {results !== null && results.length === 0 && !querying && !error && (
        <p className="empty-hint">
          Keine offenen Posten im abgefragten Bereich und Zeitraum.
        </p>
      )}

      {(results ?? []).map((r) => (
        <div
          key={r.lease.id}
          className="card"
          style={{ marginBottom: "1rem" }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "baseline",
              marginBottom: "0.75rem",
              flexWrap: "wrap",
              gap: "0.5rem",
            }}
          >
            <h2 style={{ margin: 0 }}>
              {getTenantName(r.lease.tenant_profile_id)}
              <span
                style={{
                  fontSize: "0.85rem",
                  fontWeight: 400,
                  color: "var(--text-muted)",
                  marginLeft: "0.5rem",
                }}
              >
                {getPropertyName(r.lease.unit_id)} / Einheit{" "}
                {getUnitLabel(r.lease.unit_id)} · Vertrag ab {formatDate(r.lease.valid_from)}{r.lease.valid_to ? ` bis ${formatDate(r.lease.valid_to)}` : ""}
              </span>
            </h2>
            <span
              style={{
                fontFamily: "var(--mono)",
                fontWeight: 700,
                fontSize: "1.05rem",
                color: r.totalOpen > 0n ? "#b71c1c" : r.totalOpen < 0n ? "#2e7d32" : undefined,
              }}
            >
              Zeitraumsaldo: {formatMoney(r.totalOpen)}
            </span>
          </div>

          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th style={{ textAlign: "right" }}>Offen</th>
                  <th style={{ textAlign: "right" }}>Soll</th>
                  <th style={{ textAlign: "right" }}>Ist</th>
                  <th>Periode</th>
                  <th>Typ</th>
                </tr>
              </thead>
              <tbody>
                {r.items.map((item, idx) => {
                  const openVal = parseFloat(item.open_amount);
                  return (
                    <tr key={idx}>
                      <td
                        className="whitespace-nowrap"
                        style={{
                          textAlign: "right",
                          fontFamily: "var(--mono)",
                          fontWeight: 600,
                          color: openVal > 0 ? "#b71c1c" : openVal < 0 ? "#2e7d32" : undefined,
                        }}
                      >
                        {formatMoney(centsFromDecimal(item.open_amount))}
                      </td>
                      <td
                        className="whitespace-nowrap"
                        style={{
                          textAlign: "right",
                          fontFamily: "var(--mono)",
                        }}
                      >
                        {formatMoney(centsFromDecimal(item.soll))}
                      </td>
                      <td
                        className="whitespace-nowrap"
                        style={{
                          textAlign: "right",
                          fontFamily: "var(--mono)",
                        }}
                      >
                        {formatMoney(centsFromDecimal(item.ist))}
                      </td>
                      <td>
                        {item.period_year
                          ? `${item.period_year}${item.period_month ? "/" + String(item.period_month).padStart(2, "0") : ""}`
                          : "—"}
                      </td>
                      <td>
                        {PAYMENT_TYPE_LABELS[item.payment_type] ?? item.payment_type}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div style={{ marginTop: "0.5rem", display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <Link to="/mietkonto" className="btn btn--small" id={openItemsActionId(rowContext(r, "account"))}
              state={{ openItems: rowContext(r, "account") }} onClick={event => rememberReturn(event, rowContext(r, "account"))}>
              Zum Mietkonto
            </Link>
            {r.totalOpen > 0n && canPrepare && (
              <Link
                to={`/mahnungen?create=tenant&tenant_profile_id=${encodeURIComponent(r.lease.tenant_profile_id)}&lease_agreement_id=${encodeURIComponent(r.lease.id)}&period_start=${encodeURIComponent(periodStart)}&period_end=${encodeURIComponent(periodEnd)}${scopeId ? `&accounting_scope_id=${encodeURIComponent(scopeId)}` : ""}`}
                className="btn btn--primary btn--small"
                id={openItemsActionId(rowContext(r, "draft"))}
                state={{ openItems: rowContext(r, "draft") }}
                onClick={event => rememberReturn(event, rowContext(r, "draft"))}
              >
                Mahnentwurf vorbereiten
              </Link>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
