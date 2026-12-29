import { centsFromDecimal, formatDate, formatDirectedMoney, formatMoney, formatMonthYear, OPEN_BALANCE_WORDS, OWED_PLAIN_WORDS } from "../lib/format";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { headerRow } from "../lib/utils";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { DateField } from "../components/ui/date-field";
import { personName } from "../lib/personName";
/**
 * Open items page -- overview of offene Posten across all leases.
 *
 * Loads one complete scoped result and displays a summary per tenant/lease.
 * An amount with a direction reads as its word and the unsigned amount: „Rückstand 100,00 €“, „Guthaben 144,60 €“.
 */

import { useEffect, useState, useCallback, useContext, useRef, type FormEvent, type MouseEvent } from "react";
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
import { api, ApiError, errorMessage } from "../api/client";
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
          setError(errorMessage(err));
        }
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    loadLookups();
  }, [loadLookups]);

  function getPersonName(personId: string): string {
    return personName(persons.find((p) => p.id === personId));
  }

  function getTenantName(tenantProfileId: string): string {
    const tp = tenantProfiles.find((t) => t.id === tenantProfileId);
    return tp ? getPersonName(tp.person_id) : "—";
  }

  function getUnitLabel(unitId: string): string {
    const unit = units.find((u) => u.id === unitId);
    return unit ? unit.number : "—";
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
      setError(errorMessage(err));
    } finally {
      setQuerying(false);
    }
  }, [leases, periodStart, periodEnd, scopeId]);

  async function loadAndRemember(event: FormEvent) {
    event.preventDefault();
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
      periodStart, periodEnd, scopeId, periodBalance: formatDirectedMoney(row.totalOpen, OPEN_BALANCE_WORDS), focus };
  }

  function rememberReturn(event: MouseEvent<HTMLAnchorElement>, context: OpenItemsContext) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    navigate(location.pathname, { replace: true, state: { openItems: context } });
  }

  if (loading) return <ListState loading error={null} empty={null} />;

  return (
    <div className="today dunning-journey grid gap-6 [&>*]:!my-0">
      <h1 ref={headingRef} tabIndex={-1}>Offene Posten</h1>
      <p className="muted">Diese Liste zeigt nur Posten aus Mietverhältnissen, kein Hausgeld der Eigentümer. Hausgeld-Rückstände sehen Sie im{" "}
        <Link to="/mietkonto" className="link underline">Mietkonto</Link> unter der Ansicht „Einheit (Hausgeld)“.</p>

      {error && <Notice tone="error">{error}</Notice>}

      {/* Period selection */}
      <form className="card grid gap-4 [&>*]:!my-0" onSubmit={event => void loadAndRemember(event)}>
        <h2>Zeitraum wählen</h2>
        <fieldset disabled={querying} className="form-grid select-caption-grid min-w-0 border-0 p-0 [&>*]:!my-0"  onChangeCapture={() => { restoreQuery.current = false; restoreFocus.current = undefined; setResults(null); setError(null); }}>
          <div className="form-full-width">
            <AccountingScopeSelector kind="MIET" capability="read" explainNone value={scopeId} onChange={id => { setPrepareScope(null); setScopeId(id); }} />
          </div>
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
          <div className="form-actions [&>*]:!my-0">
            <button type="submit" className="btn btn--primary" disabled={querying}>
              {querying ? "Laden…" : "Offene Posten laden"}
            </button>
          </div>
        </fieldset>
      </form>

      {auth && <DunningBatch periodStart={periodStart} periodEnd={periodEnd} properties={properties} />}

      {/* Results */}
      {results !== null && <p className="muted">Zeitraum: {formatDate(periodStart)} – {formatDate(periodEnd)}. Der Zeitraumsaldo umfasst auch noch nicht fällige Beträge. Fälligkeit und Rückstand können Sie im Mietkonto prüfen.</p>}
      {results !== null && results.length === 0 && !querying && !error && (
        <div className="card grid gap-4 [&>*]:!my-0"><ListState loading={false} error={null} empty="Keine offenen Posten vorhanden." flush /></div>
      )}

      {(results ?? []).map((r) => (
        <div
          key={r.lease.id}
          className="card grid gap-4 [&>*]:!my-0"
        >
          <div className={headerRow}>
            <h2 className="grid gap-2 [&>*]:!my-0">
              <span><BreakableText>{getTenantName(r.lease.tenant_profile_id)}</BreakableText></span>
              <span className="text-sm font-normal text-muted-foreground">
                <BreakableText>{getPropertyName(r.lease.unit_id)}</BreakableText> / Einheit{" "}
                <BreakableText>{getUnitLabel(r.lease.unit_id)}</BreakableText> · Vertrag ab {formatDate(r.lease.valid_from)}{r.lease.valid_to ? ` bis ${formatDate(r.lease.valid_to)}` : ""}
              </span>
            </h2>
            <span className="amount font-semibold">
              Zeitraumsaldo: {formatDirectedMoney(r.totalOpen, OPEN_BALANCE_WORDS)}
            </span>
          </div>

          <DataTable wide>
              <thead>
                <tr>
                  <th className="numeric">Offen</th>
                  <th className="numeric">Soll</th>
                  <th className="numeric">Ist</th>
                  <th>Periode</th>
                  <th>Typ</th>
                </tr>
              </thead>
              <tbody>
                {r.items.map((item, idx) => {
                  return (
                    <tr key={idx}>
                      <td className="numeric">
                        <span className="amount">{formatDirectedMoney(centsFromDecimal(item.open_amount), OWED_PLAIN_WORDS)}</span>
                      </td>
                      <td className="numeric">
                        <span className="amount">{formatMoney(centsFromDecimal(item.soll))}</span>
                      </td>
                      <td className="numeric">
                        <span className="amount">{formatMoney(centsFromDecimal(item.ist))}</span>
                      </td>
                      <td>
                        {item.period_year
                          ? formatMonthYear(item.period_month, item.period_year)
                          : "—"}
                      </td>
                      <td>
                        {PAYMENT_TYPE_LABELS[item.payment_type] ?? "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>

          <div className="actions [&>*]:!my-0">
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
