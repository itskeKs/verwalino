import { Notice } from "../components/ui/notice";
import { useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { formatDate } from "../lib/format";
import { ROLE_LABELS } from "../lib/roles";
import { Link } from "react-router-dom";
import {
  CalendarClock,
  Plus,
  ReceiptText,
  Calculator,
  BellRing,
  ShieldCheck,
  ChevronRight,
  type LucideIcon,
} from "lucide-react";
import {
  getMyOrganization,
  getFristenContext,
  listFristen,
  listProperties,
  listPersons,
} from "../api/endpoints";
import type { Organization, DeadlineItem } from "../api/types";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { DashboardKpis } from "../components/DashboardKpis";
import { OrganizationQuotaCard } from "../components/OrganizationQuotaCard";
import { useAuth } from "../auth/useAuth";
import { Card, CardHeader, CardTitle, CardContent } from "../components/ui/card";

import { WorkOverview, type HausgeldContext } from "../components/today/WorkOverview";
import "./DashboardPage.css";

interface QuickAction {
  to: string;
  label: string;
  icon: LucideIcon;
}

const QUICK_ACTIONS: QuickAction[] = [
  { to: "/objekte", label: "Objekt anlegen", icon: Plus },
  { to: "/kosten", label: "Kosten erfassen", icon: ReceiptText },
  { to: "/abrechnungen", label: "Abrechnung erstellen", icon: Calculator },
  { to: "/fristen", label: "Fristen prüfen", icon: CalendarClock },
  { to: "/mahnungen", label: "Mahnungen", icon: BellRing },
  { to: "/personen", label: "Personen & Datenschutz", icon: ShieldCheck },
];

/**
 * The count of the OFFENE_POSTEN row of /api/fristen, or null where the row reports none: status OK is
 * zero, shown only where zero is a statement about tenant arrears (no scope or a rental scope); a WEG
 * scope keeps "nicht ausgewiesen". Only an OVERDUE row carries a count, and only in its text (recorded debt).
 */
function overdueItemsCount(row: DeadlineItem | undefined, zeroIsReported: boolean): number | null {
  if (row?.status === "OK") return zeroIsReported ? 0 : null;
  if (row?.status !== "OVERDUE") return null;
  const digits = row.detail.match(/\d+/);
  return digits ? Number(digits[0]) : null;
}

/**
 * The failures of several requests of one outage: each sentence once, compared without its request ID, and one ID for support.
 */
function distinctMessages(messages: string[]): string {
  const requestId = / \(Request-ID: ([^)]*)\)$/;
  const texts = new Set(messages.map(message => message.replace(requestId, "")));
  const last = messages.flatMap(message => message.match(requestId)?.[1] ?? []).pop();
  return [...texts].join(" · ") + (last ? ` (Request-ID: ${last})` : "");
}

function calendarIso(date: Date): string {
  const [day, month, year] = formatDate(date.toISOString()).split(".");
  return `${year}-${month}-${day}`;
}

export function DashboardPage() {
  const { session } = useAuth();
  return <DashboardContent key={`${session?.organization_id}:${session?.user_id}:${session?.role}`} />;
}

function DashboardContent() {
  const { session } = useAuth();
  const [org, setOrg] = useState<Organization | null>(null);
  const [fristen, setFristen] = useState<DeadlineItem[] | null>(null);
  const [properties, setProperties] = useState<Awaited<ReturnType<typeof listProperties>> | null>(null);
  const [personCount, setPersonCount] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [masterError, setMasterError] = useState<string | null>(null);
  const [masterLoading, setMasterLoading] = useState(true);
  const [scopeRequired, setScopeRequired] = useState<boolean | null>(null);
  const [revision, setRevision] = useState(0);
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [scopeType, setScopeType] = useState<string | null>(null);
  const [scopePropertyId, setScopePropertyId] = useState<string | null>(null);
  const [scopeContextReady, setScopeContextReady] = useState(false);
  const [resultScope, setResultScope] = useState<string | null | undefined>(undefined);
  const loading = resultScope !== scopeId;
  const today = calendarIso(new Date());

  useEffect(() => {
    let cancelled = false;
    Promise.allSettled([getMyOrganization(), listProperties(), listPersons()])
      .then(([o, props, persons]) => {
        if (cancelled) return;
        setOrg(o.status === "fulfilled" ? o.value : null);
        setProperties(props.status === "fulfilled" ? props.value : null);
        setPersonCount(persons.status === "fulfilled" ? persons.value.length : null);
        const failures = [o, props, persons].filter(result => result.status === "rejected");
        setMasterError(failures.length ? distinctMessages(failures.map(result => errorMessage(result.reason, "Bitte erneut versuchen."))) : null);
        setMasterLoading(false);
      });
    return () => { cancelled = true; };
  }, [session?.organization_id, session?.user_id]);

  useEffect(() => {
    let cancelled = false;
    let contextConfirmed = false;
    void (async () => {
      try {
        const context = await getFristenContext();
        if (cancelled) return;
        if (typeof context.requires_accounting_scope !== "boolean") throw new Error("Fristenkontext nicht verfügbar");
        contextConfirmed = true;
        setScopeRequired(context.requires_accounting_scope);
        setScopeContextReady(true);
        if (context.requires_accounting_scope && !scopeId) {
          setFristen(null); setError(null); setResultScope(scopeId);
          return;
        }
        const rows = await listFristen(today, scopeId || undefined);
        if (!cancelled) { setFristen(rows); setError(null); setResultScope(scopeId); }
      } catch (reason) {
        if (!cancelled) {
          if (!contextConfirmed) setScopeContextReady(false);
          setFristen(null);
          setError(errorMessage(reason, "Bitte erneut versuchen."));
          setResultScope(scopeId);
        }
      }
    })();
    return () => { cancelled = true; };
  }, [scopeId, revision, today, session?.organization_id, session?.user_id]);

  const financeAvailable = !loading && fristen !== null;
  const actionItems = financeAvailable ? fristen.filter(f => f.status === "OVERDUE" || f.status === "DUE") : [];
  const overdue = actionItems.filter(f => f.status === "OVERDUE").length;
  const due = actionItems.length - overdue;

  const openItemsEntry = fristen?.find((f) => f.kind === "OFFENE_POSTEN");
  const openItemsCount = overdueItemsCount(openItemsEntry, !scopeId || scopeType === "MIET");
  const openItemsAvailable = financeAvailable && openItemsCount !== null;

  const needsScope = scopeRequired && !scopeId;
  const setScope = (id: string | null, type?: string | null, propertyId?: string | null) => {
    if (id === scopeId) return;
    setResultScope(undefined);
    setScopeContextReady(false);
    setScopeId(id);
    setScopeType(type ?? null);
    setScopePropertyId(propertyId ?? null);
  };
  // The context request answers whether a Hausgeld read may run unscoped; until it has, or when it failed, nothing is known.
  const hausgeldContext: HausgeldContext = !scopeContextReady ? (loading ? "loading" : "failed")
    : scopeId === null && scopeRequired !== false ? "scope-needed" : "ready";
  const retryDeadlines = () => {
    setResultScope(undefined);
    setScopeContextReady(false);
    setRevision(n => n + 1);
  };

  return (
    <WorkOverview
      today={today}
      organizationName={org?.name}
      properties={properties}
      canWrite={session?.role === "OWNER_ADMIN" || session?.role === "CLERK"}
      userId={session?.user_id}
      deadlines={actionItems}
      deadlinesReady={financeAvailable}
      deadlinesLoading={loading}
      scopeId={scopeId}
      scopeType={scopeType}
      scopePropertyId={scopePropertyId}
      hausgeldContext={hausgeldContext}
      onRetryHausgeldContext={retryDeadlines}
      propertiesFailed={!masterLoading && properties === null}
      summary={
        <dl className="today-totals" aria-label="Kennzahlen">
          <SummaryMetric one="Frist überfällig" many="Fristen überfällig" value={loading ? "…" : financeAvailable ? overdue : "—"}
            to="/fristen" urgent={overdue > 0}
            hint={loading ? undefined : !financeAvailable ? "Nicht verfügbar" : due > 0 ? `${due} fällig` : undefined} />
          <SummaryMetric one="Objekt" many="Objekte" value={masterLoading ? "…" : properties?.length ?? "—"} to="/objekte" />
          <SummaryMetric one="Person" many="Personen" value={masterLoading ? "…" : personCount ?? "—"} to="/personen" />
          <SummaryMetric one="Überfälliger Posten" many="Überfällige Posten" value={loading ? "…" : openItemsCount ?? "—"} to="/offene-posten"
            hint={loading ? undefined : !financeAvailable ? "Nicht verfügbar" : !openItemsAvailable ? "Für diesen Bereich nicht ausgewiesen" : openItemsCount > 0 ? "Mahnwesen prüfen" : "keine offenen Posten"} />
        </dl>
      }
      financialContext={
        <>
          <details className="today-scope" open={needsScope ? true : undefined}>
            <summary>{scopeId ? "Gewählter Abrechnungskreis" : "Abrechnungskreis wählen"}</summary>
            <AccountingScopeSelector capability="read" value={scopeId} onChange={setScope} />
          </details>
          {needsScope && <p>Finanzielle Fristen: Abrechnungskreis auswählen</p>}
          {error && !loading && (
            <Notice tone="error"><div className="grid gap-2 [&>*]:!my-0">
              <p>Fristen konnten nicht geladen werden. {error}</p>
              <button type="button" className="btn" onClick={retryDeadlines}>Fristen erneut laden</button>
            </div></Notice>
          )}
        </>
      }
      notices={
        <>
          {masterError && <Notice tone="error">Stammdaten konnten nicht vollständig geladen werden. {masterError}</Notice>}
          {session?.role === "READ_ONLY" && (
            <p className="today-muted">
              Hinweis: Sie sind als „{ROLE_LABELS.READ_ONLY}“ angemeldet und können Daten nur ansehen.
            </p>
          )}
        </>
      }
    >
      <div className="today-supplement">
        <OrganizationQuotaCard />
        <DashboardKpis properties={properties} propertiesFailed={!masterLoading && properties === null} requiresScope={scopeRequired} sessionKey={`${session?.organization_id}:${session?.user_id}:${session?.role}`} />
        <Card className="grid gap-4 [&>*]:!my-0">
          <CardHeader className="pb-0 [&>*]:!my-0"><CardTitle>Schnellzugriff</CardTitle></CardHeader>
          <CardContent className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {QUICK_ACTIONS.map(a => (
              <Link key={a.to} to={a.to} className="today-quick-action">
                <a.icon aria-hidden="true" size={18} />
                <span>{a.label}</span>
                <ChevronRight aria-hidden="true" size={16} />
              </Link>
            ))}
          </CardContent>
        </Card>
      </div>
    </WorkOverview>
  );
}

function SummaryMetric({ one, many, value, to, hint, urgent }: {
  /** The label of a count of one, and of every other value. */
  one: string;
  many: string;
  value: string | number;
  to: string;
  hint?: string;
  urgent?: boolean;
}) {
  const label = value === 1 ? one : many;
  return (
    <div>
      <dt className="sr-only">{label}</dt>
      <dd>
        <Link to={to} aria-label={[label, value, hint].filter(part => part !== undefined).join(" ")}>
          <strong className={urgent ? "today-overdue" : undefined}>{value}</strong>
          <span>{label}</span>
          {hint && <small>{hint}</small>}
        </Link>
      </dd>
    </div>
  );
}
