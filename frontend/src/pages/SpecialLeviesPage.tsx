import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { createSpecialLevy, listSpecialLevies, listProperties, listUnits, listOwnerProfiles, listPersons, listMeetings, listAgendaItems, listResolutions, listRegisterEntries, linkSpecialLevyResolution } from "../api/endpoints";
import type { SpecialLevy, Property, Unit, OwnerProfile, Person } from "../api/types";
import { useAuth } from "../auth/useAuth";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { amountReader } from "../lib/germanAmount";
import { formatMeaNumber } from "../lib/mea";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";

function validDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value && value >= "0001-01-01";
}
interface ResolutionChoice {
  id: string; label: string; date: string; top: number | null; href: string; adopted: boolean;
}
const errorText = (error: unknown) => error instanceof Error ? errorMessage(error) : "Anfrage fehlgeschlagen. Bitte erneut versuchen.";
/** A refusal keeps its structured code: the list and the creation of one scope may be refused for the same cause. */
interface Failure { message: string; code?: string }
const failure = (error: unknown): Failure => ({ message: errorText(error), code: error instanceof ApiError ? error.code : undefined });
const sameCause = (code: string | undefined, other: Failure | null) => code !== undefined && other?.code === code;
const missingResolutionMessage = "Eine Sonderumlage braucht einen Beschluss.";
const prepareScopeLabel = "Abrechnungskreis der Sonderumlage";

export default function SpecialLeviesPage() {
  const [searchParams] = useSearchParams();
  const { hash } = useLocation();
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [context, setContext] = useState<{ properties: Property[]; units: Unit[]; owners: OwnerProfile[]; persons: Person[] } | null>(null);
  const [contextError, setContextError] = useState<string | null>(null);
  const [contextRevision, setContextRevision] = useState(0);
  const [propertyId, setPropertyId] = useState(searchParams.get("property_id") ?? "");
  const [readScope, setReadScope] = useState<string | null>(searchParams.get("accounting_scope_id"));
  const [prepareScope, setPrepareScope] = useState<string | null>(null);
  const [readValid, setReadValid] = useState(true);
  const [prepareValid, setPrepareValid] = useState(true);
  const [amount, setAmount] = useState("");
  const [dueDate, setDueDate] = useState("");
  const [resolutionId, setResolutionId] = useState("");
  const [resolutions, setResolutions] = useState<ResolutionChoice[]>([]);
  const [resolutionsLoading, setResolutionsLoading] = useState(false);
  const [resolutionError, setResolutionError] = useState<string | null>(null);
  const [resolutionRevision, setResolutionRevision] = useState(0);
  const [linkChoices, setLinkChoices] = useState<Record<string, string>>({});
  const [rows, setRows] = useState<SpecialLevy[]>([]);
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState(false);
  const [saved, setSaved] = useState(false);
  const [scopeMissing, setScopeMissing] = useState(false);
  const [error, setError] = useState<Failure | null>(null);
  const [listError, setListError] = useState<Failure | null>(null);
  const [revision, setRevision] = useState(0);
  const alive = useRef(false);
  const generation = useRef(0);
  const listGeneration = useRef(0);
  const saving = useRef(false);
  const createdRows = useRef<SpecialLevy[]>([]);

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    let current = true;
    Promise.all([listProperties(), listUnits(), listOwnerProfiles(), listPersons()]).then(([properties, units, owners, persons]) => {
      if (current) { setContext({ properties, units, owners, persons }); setContextError(null); }
    }).catch(err => { if (current) setContextError(errorText(err)); });
    return () => { current = false; };
  }, [contextRevision]);

  useEffect(() => {
    const request = ++listGeneration.current;
    let current = true;
    if (!propertyId || !readScope || !readValid) return;
    listSpecialLevies(readScope, propertyId).then(items => {
      if (current && alive.current && request === listGeneration.current) {
        const confirmed = createdRows.current.filter(item => item.property_id === propertyId && item.accounting_scope_id === readScope);
        setRows([...confirmed, ...items.filter(item => !confirmed.some(created => created.id === item.id))]);
        setListError(null);
      }
    }).catch(err => {
      if (current && alive.current && request === listGeneration.current) {
        const failed = failure(err);
        setListError(failed); setError(shown => sameCause(failed.code, shown) ? null : shown);
      }
    }).finally(() => {
      if (current && alive.current && request === listGeneration.current) setLoading(false);
    });
    return () => { current = false; };
  }, [propertyId, readScope, readValid, revision]);

  useEffect(() => {
    if (!propertyId) return;
    let current = true;
    setResolutionsLoading(true);
    Promise.all([listMeetings(propertyId), listRegisterEntries(propertyId)]).then(async ([meetings, entries]) => {
      const choices = await Promise.all(meetings.map(async meeting => {
        const [items, meetingResolutions] = await Promise.all([listAgendaItems(meeting.id), listResolutions(meeting.id)]);
        return meetingResolutions.map(resolution => {
          const entry = entries.find(item => item.resolution_id === resolution.id);
          const date = entry?.resolution_date ?? meeting.meeting_date;
          const top = items.find(item => item.id === resolution.agenda_item_id)?.item_number ?? null;
          return { id: resolution.id, date, top, adopted: resolution.result === "ANGENOMMEN",
            label: `${formatDate(date)} · ${top === null ? "ohne TOP" : `TOP ${top}`} · ${resolution.wording}`,
            href: entry ? `/beschluss-sammlung?property_id=${encodeURIComponent(propertyId)}#beschluss-${entry.id}` : `/versammlungen/${meeting.id}` };
        });
      }));
      if (current) { setResolutions(choices.flat()); setResolutionError(null); }
    }).catch(err => { if (current) { setResolutions([]); setResolutionError(errorText(err)); } }).finally(() => { if (current) setResolutionsLoading(false); });
    return () => { current = false; };
  }, [propertyId, resolutionRevision]);

  useEffect(() => {
    if (!loading && hash.startsWith("#sonderumlage-")) document.getElementById(hash.slice(1))?.scrollIntoView();
  }, [rows, loading, hash]);

  function changeProperty(id: string) {
    generation.current++; listGeneration.current++;
    createdRows.current = [];
    setResolutionId(""); setResolutions([]); setResolutionError(null); setLinkChoices({});
    setPropertyId(id); setReadScope(null); setPrepareScope(null); setRows([]);
    setReadValid(true); setPrepareValid(true); setLoading(false); setError(null); setListError(null);
    setSaved(false); setScopeMissing(false);
  }
  function changeReadScope(id: string | null) {
    generation.current++; listGeneration.current++;
    setReadScope(id); setRows([]); setListError(null); setLoading(!!id);
  }
  async function create(event: React.FormEvent) {
    event.preventDefault();
    if (saving.current || !canWrite || !propertyId || !prepareValid) return;
    if (!prepareScope) { setError(null); setScopeMissing(true); return; }
    const amounts = amountReader();
    const normalized = amounts.required("Betrag (EUR)", amount, { nonNegative: true });
    if (amounts.refusal) { setError({ message: amounts.refusal.message }); return; }
    if (!/[1-9]/.test(normalized)) { setError({ message: "Betrag (EUR): Der Betrag muss größer als 0,00 sein." }); return; }
    if (!validDate(dueDate)) { setError({ message: "Bitte ein gültiges Fälligkeitsdatum angeben." }); return; }
    if (!resolutionId) { setError({ message: missingResolutionMessage }); return; }
    saving.current = true; setPending(true); setError(null); setSaved(false);
    const request = generation.current;
    // A list started before this mutation must not remove its newly persisted result.
    listGeneration.current++;
    setLoading(false);
    try {
      const created = await createSpecialLevy({ property_id: propertyId, accounting_scope_id: prepareScope, amount: normalized, due_date: dueDate, resolution_id: resolutionId });
      if (!alive.current || request !== generation.current) return;
      listGeneration.current++;
      setAmount(""); setSaved(true);
      createdRows.current = [created, ...createdRows.current.filter(item => item.id !== created.id)];
      if (readScope === prepareScope) setRows(items => [created, ...items.filter(item => item.id !== created.id)]);
      else { setRows([created]); setReadScope(prepareScope); }
      setListError(null);
    } catch (err) {
      if (alive.current && request === generation.current) {
        const failed = failure(err);
        setError(failed); setListError(shown => sameCause(failed.code, shown) ? null : shown);
      }
    } finally {
      saving.current = false;
      if (alive.current) setPending(false);
    }
  }
  async function linkResolution(row: SpecialLevy) {
    const reference = linkChoices[row.id];
    if (saving.current || !reference || !canWrite || prepareScope !== row.accounting_scope_id || !prepareValid) return;
    saving.current = true; setPending(true); setError(null); setSaved(false);
    const request = generation.current;
    listGeneration.current++;
    setLoading(false);
    try {
      const linked = await linkSpecialLevyResolution(row.id, reference);
      if (!alive.current || request !== generation.current) return;
      listGeneration.current++;
      createdRows.current = [linked, ...createdRows.current.filter(item => item.id !== linked.id)];
      setRows(items => items.map(item => item.id === linked.id ? linked : item));
    } catch (err) {
      if (alive.current && request === generation.current) {
        const failed = failure(err);
        setError(failed); setListError(shown => sameCause(failed.code, shown) ? null : shown);
      }
    } finally {
      saving.current = false;
      if (alive.current) setPending(false);
    }
  }
  function resolutionOptions() {
    return <><option value="">Angenommenen Beschluss wählen</option>
      {resolutions.filter(item => item.adopted).map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</>;
  }
  function resolutionLink(row: SpecialLevy) {
    const reference = resolutions.find(item => item.id === row.resolution_id);
    if (row.resolution_id) return <p>Beschluss: {reference ? <Link to={reference.href}>{formatDate(reference.date)} · {reference.top === null ? "ohne TOP" : `TOP ${reference.top}`}</Link> : resolutionsLoading ? "Lade Beschluss…" : "Beschluss nicht verfügbar."}</p>;
    return <><p>ohne Beschlussbezug</p>
      {canWrite && prepareScope === row.accounting_scope_id && prepareValid && <div className="grid gap-4 [&>*]:!my-0">
        <label className="select-caption-stack">Beschluss einmalig zuordnen<Select className="w-full min-w-0" value={linkChoices[row.id] ?? ""} disabled={pending || !!resolutionError}
          onChange={event => setLinkChoices(items => ({ ...items, [row.id]: event.target.value }))}>{resolutionOptions()}</Select></label>
        <p className="muted">Der Beschlussbezug wird einmalig festgeschrieben. Betrag, Fälligkeit und Anteile bleiben unverändert.</p>
        <div className="actions"><button className="btn" disabled={pending || !linkChoices[row.id]} onClick={() => linkResolution(row)}>Beschluss zuordnen</button></div>
      </div>}
    </>;
  }
  function ownerLabel(id: string): string {
    const owner = context?.owners.find(item => item.id === id);
    const person = context?.persons.find(item => item.id === owner?.person_id);
    return person ? person.company_name || `${person.first_name} ${person.last_name}`.trim() : "Eigentümer nicht verfügbar";
  }
  function unitLabel(id: string): string {
    const unit = context?.units.find(item => item.id === id);
    return unit ? `Einheit ${unit.number}${unit.location ? ` · ${unit.location}` : ""}` : "Einheit nicht verfügbar";
  }
  return <div className="weg-page grid gap-6 [&>*]:!my-0">
    <h1>Sonderumlagen</h1>
    <p><Link to="/mietkonto">Eigentümerkonto</Link> · <Link to="/mahnungen">Mahnungen</Link></p>
    <p className="muted">Die Anteile werden beim Anlegen serverseitig nach MEA festgeschrieben. Fällige Beträge erscheinen im Eigentümerkonto und im bestehenden Mahnwesen.</p>
    {contextError && <Notice tone="error">{contextError} <button className="btn" onClick={() => setContextRevision(v => v + 1)}>Stammdaten erneut laden</button></Notice>}
    {!context && !contextError && <ListState loading error={null} empty={null} />}
    <div className="card form-grid select-caption-grid [&>*]:!my-0">
      <label className="select-caption-stack">WEG-Objekt *<Select aria-label="WEG-Objekt *" value={propertyId} disabled={!context} onChange={e => changeProperty(e.target.value)}>
        <option value="">WEG-Objekt wählen</option>
        {context?.properties.filter(item => item.management_type === "WEG" || item.management_type === "MISCH").map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
      </Select></label>
      {propertyId && <AccountingScopeSelector key={`read-${propertyId}`} propertyId={propertyId} kind="WEG" capability="read" value={readScope} onChange={changeReadScope} onValidityChange={setReadValid} />}
      <div className="actions form-full-width">
        <button className="btn" disabled={!propertyId || !readScope || !readValid || loading || pending} onClick={() => { setLoading(true); setListError(null); setRevision(v => v + 1); }}>Aktualisieren</button>
      </div>
    </div>
    {resolutionError && <Notice tone="error">{resolutionError} <button className="btn" onClick={() => setResolutionRevision(value => value + 1)}>Beschlüsse erneut laden</button></Notice>}
    {canWrite && propertyId && <form className="card form-grid select-caption-grid [&>*]:!my-0" onSubmit={create} onChange={() => setSaved(false)}>
      <h2 className="form-full-width">Sonderumlage anlegen</h2>
      <AccountingScopeSelector key={`prepare-${propertyId}`} propertyId={propertyId} kind="WEG" capability="prepare" value={prepareScope} label={prepareScopeLabel} onChange={id => { generation.current++; setPrepareScope(id); setScopeMissing(false); }} onValidityChange={setPrepareValid} />
      {scopeMissing && <div className="form-full-width"><Notice tone="error">Bitte den {prepareScopeLabel} wählen.</Notice></div>}
      <label className="select-caption-stack">Beschluss *<Select aria-label="Beschluss *" className="w-full min-w-0" required value={resolutionId} disabled={pending || !!resolutionError}
        onInvalid={event => { event.preventDefault(); setError({ message: missingResolutionMessage }); }}
        onChange={event => setResolutionId(event.target.value)}>{resolutionOptions()}</Select></label>
      <label className="select-caption-stack">Betrag (EUR) *<input aria-label="Betrag (EUR) *" type="text" inputMode="decimal" required value={amount} onChange={e => setAmount(e.target.value)} /></label>
      <label className="select-caption-stack">Fällig am *<DateField aria-label="Fällig am *" required value={dueDate} onChange={e => setDueDate(e.target.value)} /></label>
      <div className="actions form-full-width">
        <button className="btn btn--primary" type="submit" disabled={pending || !prepareValid || !context || !!resolutionError}>Sonderumlage anlegen</button>
      </div>
      {pending && <p role="status" className="form-full-width">Sonderumlage wird angelegt…</p>}
      {saved && <div className="form-full-width"><Notice tone="success" confirmation onClose={() => setSaved(false)}>Sonderumlage gespeichert.</Notice></div>}
    </form>}
    {error && <Notice tone="error">{error.message}</Notice>}
    <ListState flush loading={loading} error={listError?.message ?? null}
      retry={() => { setLoading(true); setListError(null); setRevision(v => v + 1); }} empty={null} />
    {!loading && !listError && readScope && readValid && rows.length === 0 &&
      <div className="card grid gap-4 [&>*]:!my-0"><ListState flush loading={false} error={null} empty="Keine Sonderumlagen vorhanden." /></div>}
    {!readScope && <p>Bitte WEG-Objekt und Abrechnungskreis wählen.</p>}
    {readScope && !readValid && <Notice tone="error">Bitte einen verfügbaren Abrechnungskreis wählen.</Notice>}
    {readScope && readValid && !listError && rows.map(row => <section className="card grid gap-4 [&>*]:!my-0" key={row.id} id={`sonderumlage-${row.id}`}>
      <h2>Sonderumlage · {formatMoney(centsFromDecimal(row.amount))}</h2><p>Fällig am {formatDate(row.due_date)}</p>
      {resolutionLink(row)}
      <DataTable><thead><tr><th>Eigentümer</th><th>Einheit</th><th>MEA</th><th className="numeric">Anteil</th></tr></thead>
        <tbody>{row.allocations.map((item, index) => <tr key={`${item.owner_profile_id}-${item.unit_id}-${index}`}><td><BreakableText>{ownerLabel(item.owner_profile_id)}</BreakableText></td><td><BreakableText>{unitLabel(item.unit_id)}</BreakableText></td><td>{formatMeaNumber(item.mea)}</td><td className="numeric">{formatMoney(centsFromDecimal(item.amount))}</td></tr>)}</tbody>
      </DataTable>
    </section>)}
  </div>;
}
