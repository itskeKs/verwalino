import { headerRow } from "../lib/utils";
import { managementLabel } from "../lib/domainLabels";
import { ListState } from "../components/ui/list-state";
import { Select } from "../components/ui/select";
import { countOf, formatDateTime } from "../lib/format";
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { exceptionApi, exceptionCauses, type ExceptionCase, type ExceptionWorkflow } from '../api/exceptions';
import { BreakableText } from "../components/ui/BreakableText";

export function ExceptionsPage() {
  const [workflow, setWorkflow] = useState<ExceptionWorkflow | ''>('open');
  const [cursor, setCursor] = useState<string>(); const [generation, setGeneration] = useState(0);
  const [page, setPage] = useState<{ items: ExceptionCase[]; next_cursor: string | null } | null>(null);
  const [busy, setBusy] = useState(true); const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController(); setBusy(true); setPage(null); setError(false);
    exceptionApi.list(workflow, cursor, controller.signal).then(value => { if (!controller.signal.aborted) setPage(value); })
      .catch(() => { if (!controller.signal.aborted) setError(true); }).finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => controller.abort();
  }, [workflow, cursor, generation]);
  return <div className="intake-journey min-w-0 grid gap-6">
    <p><Link className="list-back-link link" to="/posteingang">&larr; Zum Posteingang</Link></p>
    <header className={headerRow}><div className="grid gap-2"><h1>Klärungsfälle</h1><p>Zugängliche Konflikte aus Zuordnungsvorschlägen.</p></div>
      <button className="btn" disabled={busy} onClick={() => setGeneration(value => value + 1)}>Fälle aktualisieren</button></header>
    <p>Beanspruchen und Zurückstellen dokumentieren die Bearbeitung. Die fachliche Sperre bleibt bestehen.</p>
    <div className="max-w-sm select-caption-stack"><label htmlFor="exception-filter">Bearbeitungsstand</label>
      <Select id="exception-filter" className="w-full select-padded" value={workflow}
        onChange={event => { setWorkflow(event.target.value as ExceptionWorkflow | ''); setCursor(undefined); }}>
        <option value="open">Offen</option><option value="snoozed">Zurückgestellt</option><option value="completed">Abgeschlossen</option><option value="">Alle</option>
      </Select></div>
    <ListState flush loading={busy} error={error ? "Klärungsfälle derzeit nicht verfügbar." : null}
      retry={() => setGeneration(value => value + 1)} empty={page?.items.length === 0 ? "Keine zugänglichen Fälle für diesen Bearbeitungsstand." : null} />
    {page && !busy && <>
      {page.items.map(item => <article key={item.id} className="card min-w-0 grid gap-2">
        <h2><Link className="link" to={`/klaerungsfaelle/${item.id}`}>{exceptionCauses[item.cause] ?? 'Klärung erforderlich'}</Link></h2>
        <p><BreakableText>{item.scope_label}</BreakableText> · {managementLabel(item.scope_type)}</p>
        <p>{item.workflow_state === 'snoozed' ? `Zurückgestellt bis ${formatDateTime(item.snoozed_until!)}` : item.workflow_state === 'completed' ? 'Abgeschlossen · Fachlich geklärt' : 'Offen · Fachlich ungeklärt'}</p>
        <p>{item.claimant_id ? 'Bearbeitung beansprucht' : 'Noch nicht beansprucht'} · {countOf(item.dependency_count, 'verknüpfter Vorschlag', 'verknüpfte Vorschläge')}</p>
      </article>)}
      {(cursor || page.next_cursor) && <div className="actions">{cursor && <button className="btn" onClick={() => setCursor(undefined)}>Zur ersten Seite</button>}
        {page.next_cursor && <button className="btn" onClick={() => setCursor(page.next_cursor!)}>Nächste Fälle</button>}</div>}
    </>}
  </div>;
}
