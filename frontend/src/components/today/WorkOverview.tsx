import { ListState } from "../ui/list-state";
import { Notice } from "../ui/notice";
import { Select } from "../ui/select";
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { ArrowLeft, ArrowRight, Search } from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api, errorMessage } from "../../api/client";
import { listTasks, updateTask } from "../../api/endpoints";
import type { DeadlineItem, Property, Task } from "../../api/types";
import { formatDate, formatTaskLeaseLabel } from "../../lib/format";
import { isWorkLayoutMobile, subscribeToWorkLayout } from "../navigation";
import { BreakableText } from "../ui/BreakableText";
import { HausgeldSummary } from "./HausgeldSummary";

const DEADLINE_LABELS: Record<string, string> = {
  BK_ABRECHNUNG: "Betriebskostenabrechnung",
  WEG_JAHRESABRECHNUNG: "WEG-Jahresabrechnung",
  WEG_VERMOEGENSBERICHT: "Vermögensbericht",
  WIRTSCHAFTSPLAN: "Wirtschaftsplan",
  OFFENE_POSTEN: "Überfällige offene Posten",
  BELEG_AUFBEWAHRUNG: "Beleg-Aufbewahrung",
};
const PAGE_SIZE = 50;
const SEARCH_PAGES = 5;
const SEARCH_DELAY_MS = 220;
const FILTERS = [
  { id: "all", text: "Alle" },
  { id: "mine", text: "Meine Aufgaben" },
  { id: "deadline", text: "Fristen" },
] as const;
type Filter = (typeof FILTERS)[number]["id"];

interface WorkItem {
  id: string;
  title: string;
  propertyName: string | null;
  propertyId: string | null;
  dueDate: string | null;
  overdue: boolean;
  task?: Task;
  deadline?: DeadlineItem;
}

function matchesWords(parts: (string | null | undefined)[], terms: string[]) {
  const searchable = parts.join(" ").toLocaleLowerCase("de-DE");
  return terms.every(term => searchable.includes(term));
}

function matchingTask(task: Task, terms: string[]) {
  const leaseLabel = task.lease_label ? formatTaskLeaseLabel(task.lease_label) : null;
  return matchesWords([task.title, task.property_name, task.assigned_user_name, task.unit_number, leaseLabel, task.note], terms);
}

/** What is known about the financial context that a Hausgeld read depends on. */
export type HausgeldContext = "loading" | "failed" | "scope-needed" | "ready";

interface Props {
  today: string;
  organizationName?: string;
  properties: Property[] | null;
  userId?: string;
  canWrite: boolean;
  deadlines: DeadlineItem[];
  deadlinesReady: boolean;
  deadlinesLoading: boolean;
  scopeId: string | null;
  scopeType: string | null;
  scopePropertyId: string | null;
  hausgeldContext: HausgeldContext;
  onRetryHausgeldContext: () => void;
  propertiesFailed: boolean;
  summary: ReactNode;
  financialContext: ReactNode;
  notices: ReactNode;
  children: ReactNode;
}

function endOfWindow(today: string) {
  const end = new Date(`${today}T12:00:00Z`);
  end.setUTCDate(end.getUTCDate() + 7);
  return end.toISOString().slice(0, 10);
}

function tasksLink(task: Task) {
  const filters = new URLSearchParams();
  if (task.lease_agreement_id) filters.set("lease_agreement_id", task.lease_agreement_id);
  else if (task.unit_id) filters.set("unit_id", task.unit_id);
  else if (task.property_id) filters.set("property_id", task.property_id);
  return filters.size ? `/aufgaben?${filters}` : "/aufgaben";
}

interface HausgeldScope {
  id: string;
  property_id: string;
  scope_type: string;
  whole_property: boolean;
  units: { unit_id: string }[];
}

/** A mixed property's WEG context alone does not establish membership of an individual unit. */
function HausgeldScopeGate({ scopeId, propertyId, unitId, children }: {
  scopeId: string | null; propertyId: string; unitId: string; children: ReactNode;
}) {
  const [scope, setScope] = useState<HausgeldScope | "failed" | null>(null);
  useEffect(() => {
    if (!scopeId) return;
    let current = true;
    api.get<HausgeldScope>(`/api/accounting-scopes/${encodeURIComponent(scopeId)}?capability=read`)
      .then(detail => { if (current) setScope(detail); })
      .catch(() => { if (current) setScope("failed"); });
    return () => { current = false; };
  }, [scopeId]);
  if (!scopeId) return children;
  if (!scope) return <p className="today-muted" role="status">Hausgeld wird geladen…</p>;
  if (scope === "failed") return (
    <Notice tone="error">Hausgeld derzeit nicht verfügbar. Die Zugehörigkeit der Einheit zum WEG-Abrechnungskreis konnte nicht geprüft werden. Laden Sie die Seite erneut.</Notice>
  );
  const included = scope.id === scopeId && scope.property_id === propertyId && scope.scope_type === "WEG"
    && (scope.whole_property === true || scope.units?.some(unit => unit.unit_id === unitId));
  return included ? children : null;
}

export function WorkOverview({
  today, organizationName, properties, userId, canWrite, deadlines, deadlinesReady, deadlinesLoading,
  scopeId, scopeType, scopePropertyId, hausgeldContext, onRetryHausgeldContext, propertiesFailed,
  summary, financialContext, notices, children,
}: Props) {
  const mobile = useSyncExternalStore(subscribeToWorkLayout, isWorkLayoutMobile);
  const [propertyId, setPropertyId] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const dossierId = typeof location.state?.todayDossier === "string" ? location.state.todayDossier : null;
  const openDossier = useRef<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [pagingDirection, setPagingDirection] = useState<"previous" | "next" | null>(null);
  const [revision, setRevision] = useState(0);
  const [page, setPage] = useState<{ key: string; tasks: Task[]; next: number | null } | null>(null);
  const [listError, setListError] = useState<{ key: string; message: string } | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const actionLocked = useRef(false);
  const returnTo = useRef<string | null>(null);
  const workRoot = useRef<HTMLDivElement>(null);
  const actionBar = useRef<HTMLElement>(null);
  const queueHeading = useRef<HTMLHeadingElement>(null);
  const dossierHeading = useRef<HTMLHeadingElement>(null);
  const rowButtons = useRef(new Map<string, HTMLButtonElement>());
  const dueUntil = endOfWindow(today);
  const taskFilter = filter !== "deadline";
  const assignee = filter === "mine" ? userId : undefined;
  const query = search.trim().toLocaleLowerCase("de-DE");
  const batchSize = query ? SEARCH_PAGES : 1;
  const pageKey = JSON.stringify([propertyId, assignee, dueUntil, offset, revision, query]);
  const taskPage = page?.key === pageKey ? page : null;
  const taskError = listError?.key === pageKey ? listError.message : null;
  const loading = taskPage === null && taskError === null;
  const tasks = taskPage?.tasks ?? [];

  useEffect(() => {
    if (!taskFilter) return;
    let current = true;
    async function readTasks() {
      const tasks: Task[] = [];
      const terms = query.split(/\s+/).filter(Boolean);
      let next: number | null = offset;
      try {
        for (let count = 0; count < batchSize && next !== null; count++) {
          const result = await listTasks({
            completed: false, due_until: dueUntil, offset: next, limit: PAGE_SIZE,
            property_id: propertyId || undefined, assigned_user_id: assignee,
          });
          if (!current) return;
          tasks.push(...result.items.filter(task => !task.completed && task.due_date
            && task.due_date <= dueUntil && matchingTask(task, terms)));
          next = result.next_offset;
        }
        setPage({ key: pageKey, tasks, next });
        setListError(null);
      } catch (reason) {
        if (!current) return;
        setPage({ key: pageKey, tasks, next: null });
        setListError({ key: pageKey, message: errorMessage(reason, "Bitte erneut versuchen.") });
      } finally {
        if (current) setPagingDirection(null);
      }
    }
    const timer = window.setTimeout(() => { void readTasks(); }, query ? SEARCH_DELAY_MS : 0);
    return () => { current = false; window.clearTimeout(timer); };
  }, [pageKey, dueUntil, propertyId, assignee, offset, batchSize, query, taskFilter]);

  const names = new Map(properties?.map(property => [property.id, property.name]));
  // Deadlines are not paged: they are listed once, with the first task page, and counted once.
  const deadlinesListed = filter === "deadline" || (filter === "all" && offset === 0);
  const matchingDeadlines = deadlinesListed ? deadlines.filter(row => !propertyId || row.property_id === propertyId || (row.kind === "OFFENE_POSTEN" && row.property_id === null)) : [];
  const rows: WorkItem[] = [
    ...(filter === "deadline" ? [] : tasks.map(task => ({
      id: `task:${task.id}`,
      title: task.title,
      propertyName: task.property_name,
      propertyId: task.property_id,
      dueDate: task.due_date,
      overdue: task.due_date !== null && task.due_date < today,
      task,
    }))),
    ...matchingDeadlines.map((deadline, index) => ({
      id: JSON.stringify(["deadline", deadline.kind, deadline.property_id, deadline.reference, deadline.due_date, index]),
      title: DEADLINE_LABELS[deadline.kind] ?? "Sonstige Frist",
      propertyName: deadline.property_id ? names.get(deadline.property_id) ?? deadline.reference : null,
      propertyId: deadline.property_id,
      dueDate: deadline.due_date,
      overdue: deadline.status === "OVERDUE",
      deadline,
    })),
  ];
  const terms = query.split(/\s+/).filter(Boolean);
  const filtered = rows.filter(row => row.task || matchesWords(
    [row.title, row.propertyName, row.deadline?.reference, row.deadline?.detail], terms,
  )).sort((a, b) => Number(b.overdue) - Number(a.overdue) || (a.dueDate ?? "9999").localeCompare(b.dueDate ?? "9999"));
  const active = filtered.find(row => row.id === (mobile ? dossierId : selectedId));
  const selected = active ?? (!mobile ? filtered[0] : undefined);
  const showingDossier = mobile && dossierId !== null && active !== undefined;
  const selectedProperty = properties?.find(property => property.id === selected?.propertyId);
  const unitId = selected?.task?.unit_id;
  const matchingWegScope = scopeId !== null && scopeType === "WEG" && scopePropertyId === selectedProperty?.id;
  const hausgeldProperty = selectedProperty?.management_type === "WEG"
    || (selectedProperty?.management_type === "MISCH" && !selected?.task?.lease_agreement_id);
  const canReadHausgeld = hausgeldContext === "ready" && (scopeId === null || matchingWegScope);
  const membershipScopeId = selectedProperty?.management_type === "MISCH" && canReadHausgeld ? scopeId : null;
  const waiting = filter !== "deadline" && loading;
  const visibleTaskError = filter === "deadline" ? null : taskError;
  const partial = filter !== "deadline" && taskPage?.next != null;
  // The task API gives no total and orders by creation: a count is a page's count unless this is the only page.
  const paged = filter !== "deadline" && taskPage !== null && (partial || offset > 0);
  const missingDeadlines = deadlinesListed && !deadlinesReady;
  const deadlineNote = missingDeadlines ? (deadlinesLoading ? " · Fristen werden geladen" : " · Fristen fehlen") : "";
  const countNote = visibleTaskError ? " geladen" : paged ? " auf dieser Seite" : "";
  // While the task page loads the rows are the deadlines alone: no count then, it would read as the total.
  const noRows = !waiting && !visibleTaskError && (!deadlinesListed || deadlinesReady);
  const next = taskPage?.next;
  const showPrevious = offset > 0 || (waiting && pagingDirection === "previous");
  const showNext = next != null || (waiting && pagingDirection === "next");
  const emptyMessage = filtered.length === 0 && noRows
    ? (paged ? "Auf dieser Seite gibt es keine Treffer." : query || propertyId || filter !== "all" ? "Keine passenden Vorgänge vorhanden." : "Keine fälligen Vorgänge vorhanden.")
    : null;
  const compactEmpty = emptyMessage !== null && taskFilter && !paged;
  const dateLabel = new Intl.DateTimeFormat("de-DE", {
    weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "Europe/Berlin",
  }).format(new Date(`${today}T12:00:00Z`));

  useLayoutEffect(() => {
    openDossier.current = dossierId;
    if (showingDossier) {
      returnTo.current = dossierId;
      dossierHeading.current?.focus();
    }
    else if (returnTo.current !== null) {
      (rowButtons.current.get(returnTo.current) ?? queueHeading.current)?.focus();
      returnTo.current = null;
    }
  }, [showingDossier, dossierId, active?.id]);

  function openItem(id: string) {
    setSelectedId(id);
    if (mobile) navigate(location, { state: { ...location.state, todayDossier: id } });
  }

  function closeDossier() {
    if (openDossier.current !== null) navigate(-1);
  }

  function changePage(next: number, direction: "previous" | "next" | null = null) {
    setPagingDirection(direction);
    if (direction) queueHeading.current?.focus();
    setOffset(next);
    setSelectedId(null);
  }

  async function complete(task: Task) {
    if (!canWrite || actionLocked.current) return;
    actionLocked.current = true;
    setPending(true);
    setActionError(null);
    try {
      await updateTask(task.id, { completed: true });
      setPage(current => current && ({ ...current, tasks: current.tasks.filter(row => row.id !== task.id) }));
      setSelectedId(null);
      if (showingDossier && openDossier.current === `task:${task.id}`) closeDossier();
    } catch (reason) {
      setActionError(errorMessage(reason, "Bitte erneut versuchen."));
    } finally {
      // Even a refused or failed mutation may leave the current list out of date.
      setRevision(n => n + 1);
      actionLocked.current = false;
      setPending(false);
    }
  }

  const DossierHeading = showingDossier ? "h1" : "h2";
  const RecordHeading = showingDossier ? "h2" : "h3";

  // The „Nächster Schritt“ bar sticks to the bottom of the page, above the padding of the scrolling area. The room it takes
  // from the bottom edge is the room every control keeps clear (`scroll-margin-block-end` in index.css), so a key press
  // never leaves the focused row under the bar.
  const actionShown = !!selected && (!mobile || showingDossier);
  const actionText = selected?.task ? (canWrite ? `Die Aufgabe „${selected.task.title}“ wird als erledigt markiert.` : "Die Aufgabenliste zeigt den aktuellen Stand.") : scopeId ? "Im Fristenmonitor den Abrechnungskreis erneut auswählen." : "Der Fristenmonitor zeigt den aktuellen Stand.";
  // Every commit measures the bar again (its text decides how many lines it has, and the row that is selected can swap the bar
  // for another), before a key can move the focus; a change of size without a commit (a font that arrives, a resized window) is
  // seen by the observer.
  const measureClearance = () => {
    const root = workRoot.current;
    const bar = actionBar.current;
    if (!root) return;
    if (!bar) { root.style.removeProperty("--sticky-clearance"); return; }
    let page = bar.parentElement;
    while (page && !/auto|scroll/.test(getComputedStyle(page).overflowY)) page = page.parentElement;
    const inset = page ? parseFloat(getComputedStyle(page).paddingBottom) || 0 : 0;
    root.style.setProperty("--sticky-clearance", `${bar.offsetHeight + inset + 8}px`);
  };
  useLayoutEffect(measureClearance);
  useLayoutEffect(() => {
    const root = workRoot.current;
    const bar = actionBar.current;
    if (!root || !bar || typeof ResizeObserver !== "function") return;
    const observer = new ResizeObserver(measureClearance);
    observer.observe(bar);
    return () => { observer.disconnect(); root.style.removeProperty("--sticky-clearance"); };
  }, [actionShown]);

  return (
    <div ref={workRoot} className="today grid gap-6 [&>*]:!my-0" data-layout={mobile ? "mobile" : "desktop"} data-dossier={showingDossier || undefined}>
      {!showingDossier && <>
        <div className="today-context">
          {organizationName && <span className="today-org"><BreakableText>{organizationName}</BreakableText></span>}
          <label className="select-caption-stack today-property">
            Objekt
            <Select aria-label="Objekt" value={propertyId} disabled={pending || !properties?.length} onChange={event => {
              setPropertyId(event.target.value);
              changePage(0);
            }}>
              <option value="">Alle Objekte</option>
              {properties?.map(property => <option key={property.id} value={property.id}>{property.name}</option>)}
            </Select>
          </label>
          <span className="today-muted">Aufgaben bis {formatDate(dueUntil)}</span>
        </div>
        <div className="today-heading">
          <div className="grid gap-2 [&>*]:!my-0">
            <time className="today-muted today-long-date" dateTime={today}>{dateLabel}</time>
            <h1>Arbeitsübersicht</h1>
            <p className="today-muted today-subtitle">Fällige Aufgaben und finanzielle Fristen</p>
          </div>
          {summary}
        </div>
        {notices}
        <div className="today-financial">{financialContext}</div>
      </>}
      {actionError && <Notice tone="error">Aufgabe konnte nicht erledigt werden. {actionError}</Notice>}
      <div className="today-workspace">
        {!showingDossier && (
          <section className="today-queue grid content-start gap-2 [&>*]:!my-0" aria-label="Fällige Aufgaben und Fristen">
            <header className="today-list-heading">
              <h2 className="shrink-0 whitespace-nowrap" tabIndex={-1} ref={queueHeading}>Fällig</h2>
              {!waiting && (filtered.length > 0 || noRows) && (
                <span className="today-muted">{`${filtered.length} ${filtered.length === 1 ? "Vorgang" : "Vorgänge"}${countNote}${partial ? " · weitere vorhanden" : ""}${deadlineNote}`}</span>
              )}
            </header>
            <div className="today-controls">
              <div className="today-filters actions" role="group" aria-label="Vorgänge filtern">
                {FILTERS.filter(item => item.id !== "mine" || userId).map(item => (
                  <button type="button" className="today-filter" key={item.id} aria-pressed={filter === item.id} disabled={pending} onClick={() => {
                    setFilter(item.id);
                    changePage(0);
                  }}>{item.text}</button>
                ))}
              </div>
              <label className="today-search">
                <Search size={17} aria-hidden="true" />
                <span className="sr-only">Vorgänge suchen</span>
                <input type="search" placeholder="Vorgänge suchen" value={search} disabled={pending} onChange={event => {
                  setSearch(event.target.value);
                  changePage(0);
                }} />
              </label>
            </div>
            <ListState flush loading={waiting} error={visibleTaskError && "Aufgaben konnten nicht geladen werden. " + visibleTaskError}
              empty={null} retry={pending ? undefined : () => {
                queueHeading.current?.focus();
                setRevision(n => n + 1);
              }} />
            {filtered.length > 0 && <div className="today-list grid gap-2 [&>*]:!my-0">
              <div className="today-columns" aria-hidden="true">
                <span>Frist</span><span>Objekt</span><span>Vorgang</span><span>Zuständig</span><span>Akte</span>
              </div>
              {[true, false].map(overdue => {
                const group = filtered.filter(row => row.overdue === overdue);
                if (group.length === 0) return null;
                return (
                  <div className="today-set grid gap-2 [&>*]:!my-0" key={String(overdue)}>
                    <h3 className={`today-group ${overdue ? "today-overdue" : ""}`}>{overdue ? "Überfällig" : "Fällig"}{!waiting && <> <span>· {group.length}{countNote}{deadlineNote}</span></>}</h3>
                    <ul className="today-records grid gap-2 [&>*]:!my-0">
                      {group.map(row => (
                        <li className="today-record" key={row.id}>
                          <button
                            type="button"
                            className="today-row"
                            aria-label={`Akte öffnen: ${row.title}${row.propertyName ? ` · ${row.propertyName}` : ""}${row.task?.unit_number ? ` · ${row.task.unit_number}` : ""}`}
                            aria-description={[
                              row.overdue ? "Überfällig" : "Fällig",
                              row.dueDate ? `Frist: ${formatDate(row.dueDate)}` : null,
                              row.task?.assigned_user_name ? `Zuständig: ${row.task.assigned_user_name}` : null,
                            ].filter(Boolean).join(" · ")}
                            aria-current={(selected?.id === row.id || active?.id === row.id) || undefined}
                            ref={node => { if (node) rowButtons.current.set(row.id, node); else rowButtons.current.delete(row.id); }}
                            onClick={() => openItem(row.id)}
                            disabled={pending}
                          />
                          <div className="today-record-fields" aria-hidden="true">
                            {/* A field without a value is left out of the stacked row, where no column heading says what „—“ stands for. */}
                            <span className={[row.overdue && "today-overdue", !row.dueDate && "today-empty"].filter(Boolean).join(" ") || undefined}>{row.dueDate ? <time dateTime={row.dueDate}>{formatDate(row.dueDate)}</time> : "—"}</span>
                            <strong className={row.propertyName ? undefined : "today-empty"}><BreakableText>{row.propertyName ?? "—"}</BreakableText></strong>
                            <span><strong><BreakableText>{row.title}</BreakableText></strong>{row.task?.unit_number && <small><BreakableText>{row.task.unit_number}</BreakableText></small>}</span>
                            <span className={row.task?.assigned_user_name ? "today-row-assignee" : "today-row-assignee today-empty"}>{row.task?.assigned_user_name ? <><span>Zuständig: </span><BreakableText>{row.task.assigned_user_name}</BreakableText></> : "—"}</span>
                            <span className="today-row-arrow"><ArrowRight size={17} aria-hidden="true" /></span>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>}
            {emptyMessage !== null && !compactEmpty && <ListState flush loading={false} error={null} empty={emptyMessage} />}
            {filtered.length === 0 && !noRows && !waiting && !visibleTaskError && (deadlinesLoading
              ? <p className="today-list-message" role="status">Fristen werden geladen…</p>
              : <p className="today-list-message">Finanzielle Fristen sind derzeit nicht verfügbar.</p>)}
            {filter !== "deadline" && (
              <div className="actions today-pagination">
                {query && partial && <p>Weitere Aufgaben können durchsucht werden.</p>}
                {compactEmpty && <ListState flush loading={false} error={null} empty={emptyMessage} />}
                {showPrevious && <button className="btn" type="button" onClick={() => changePage(Math.max(0, offset - PAGE_SIZE * batchSize), "previous")} disabled={pending || waiting}>Vorherige Aufgaben</button>}
                {showNext && (
                  <button className="btn" type="button" onClick={() => { if (next != null) changePage(next, "next"); }} disabled={pending || waiting}>{query ? "Weitere Aufgaben durchsuchen" : "Weitere Aufgaben"}</button>
                )}
                <Link to="/aufgaben" className="link">Alle Aufgaben</Link>
              </div>
            )}
          </section>
        )}
        {(!mobile || showingDossier) && (
          <section className="today-dossier grid content-start gap-4 [&>*]:!my-0" aria-label="Vorgangsakte">
            {showingDossier && (
              <button type="button" className="today-back" onClick={closeDossier} disabled={pending}>
                <ArrowLeft size={18} aria-hidden="true" /> Zurück zur Arbeitsübersicht
              </button>
            )}
            <DossierHeading tabIndex={-1} ref={dossierHeading}>Vorgangsakte</DossierHeading>
            {selected ? (
              <>
                <header className="today-dossier-heading grid gap-2 [&>*]:!my-0">
                  <RecordHeading>{selectedProperty ? (
                    <Link to={`/objekte/${selectedProperty.id}`} className="today-property-link"><BreakableText>{selected.propertyName ?? selectedProperty.name}</BreakableText></Link>
                  ) : <BreakableText>{selected.propertyName ?? selected.title}</BreakableText>}</RecordHeading>
                  {selected.task?.unit_number && <p className="today-muted"><BreakableText>{selected.task.unit_number}</BreakableText></p>}
                </header>
                <dl className="today-dossier-fields">
                  {selected.propertyName && <div><dt>Vorgang</dt><dd><BreakableText>{selected.title}</BreakableText></dd></div>}
                  {selected.dueDate && <div><dt>Frist</dt><dd className={selected.overdue ? "today-overdue" : undefined}><time dateTime={selected.dueDate}>{formatDate(selected.dueDate)}</time></dd></div>}
                  {selected.task?.assigned_user_name && <div><dt>Zuständig</dt><dd><BreakableText>{selected.task.assigned_user_name}</BreakableText></dd></div>}
                  {selected.task?.lease_label && <div><dt>Mietvertrag</dt><dd><BreakableText>{formatTaskLeaseLabel(selected.task.lease_label)}</BreakableText></dd></div>}
                  {selected.task?.note && <div className="today-dossier-note"><dt>Notiz</dt><dd><BreakableText>{selected.task.note}</BreakableText></dd></div>}
                  {selected.deadline && <div className="today-dossier-note"><dt><BreakableText>{selected.deadline.reference}</BreakableText></dt><dd><BreakableText>{selected.deadline.detail}</BreakableText></dd></div>}
                </dl>
                {unitId && propertiesFailed && (
                  <p className="today-muted">Ob für diese Einheit Hausgeld gilt, ist unbekannt: Die Objektliste konnte nicht geladen werden.</p>
                )}
                {unitId && hausgeldProperty && selectedProperty && (
                  <HausgeldScopeGate key={membershipScopeId} scopeId={membershipScopeId}
                    propertyId={selectedProperty.id} unitId={unitId}>
                    {hausgeldContext === "loading" ? (
                      <p className="today-muted" role="status">Hausgeld wird geladen…</p>
                    ) : hausgeldContext === "failed" ? (
                      <Notice tone="error"><div className="grid gap-2 [&>*]:!my-0">
                        <p>Hausgeld nicht verfügbar. Der Fristenkontext konnte nicht geladen werden.</p>
                        <button type="button" className="btn" onClick={onRetryHausgeldContext}>Hausgeld erneut laden</button>
                      </div></Notice>
                    ) : canReadHausgeld ? (
                      <HausgeldSummary key={JSON.stringify([selectedProperty.id, unitId, scopeId, today])}
                        unitId={unitId} propertyId={selectedProperty.id} today={today} scopeId={scopeId} />
                    ) : (
                      <p className="today-muted">Hausgeld derzeit nicht verfügbar. Prüfen Sie den WEG-Abrechnungskreis für dieses Objekt in der Arbeitsübersicht.</p>
                    )}
                  </HausgeldScopeGate>
                )}
              </>
            ) : <p className="today-muted">{waiting ? "Vorgänge werden geladen…" : visibleTaskError ? "Kein Vorgang zum Anzeigen: Die Aufgaben konnten nicht geladen werden." : "Kein Vorgang zum Anzeigen."}</p>}
          </section>
        )}
      </div>
      {actionShown && (
        <footer ref={actionBar} className="today-action">
          <div>
            <strong>Nächster Schritt</strong>
            <p><BreakableText>{actionText}</BreakableText></p>
          </div>
          {selected.task ? canWrite ? (
            <button type="button" className="btn btn--primary" aria-label={pending ? undefined : `Erledigen: ${selected.task.title}`} disabled={pending || waiting} onClick={() => { if (selected.task) void complete(selected.task); }}>{pending ? "Wird gespeichert…" : "Erledigen"}</button>
          ) : (
            <Link to={tasksLink(selected.task)} className="btn btn--primary">Aufgaben ansehen</Link>
          ) : (
            <Link to="/fristen" className="btn btn--primary">Fristenmonitor öffnen</Link>
          )}
        </footer>
      )}
      {!showingDossier && children}
    </div>
  );
}
