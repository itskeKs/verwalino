import type { ReactNode } from 'react';
import type { DeclarationRunBudget as Run, DeclarationRunStage } from '../../api/types';
import { keyTerm, keyValue } from '../../lib/utils';
import { BreakableText } from "../ui/BreakableText";

export type Usage = Pick<Run, 'usage_status' | 'reported_input_tokens' | 'reported_output_tokens' | 'input_tokens' | 'output_tokens' | 'estimated_cost_usd'>;

const STAGE_TITLES: Record<DeclarationRunStage['stage'], string> = {
  READING: 'Dokumente einlesen',
  EXTRACTION: 'Informationen extrahieren',
};

const number = (value: number | null | undefined) => value?.toLocaleString('de-DE');
// A term and its value are one caption-and-field group: 6 px apart, like every caption above its field; the term is muted, the value is not.
function Fact({ term, children }: { term: string; children: ReactNode }) {
  return <div className="grid gap-1.5"><dt className={keyTerm}>{term}</dt><dd className={keyValue}>{children}</dd></div>;
}

// The usage vocabulary is shared by the stages and the total of a run: reported, reserved, both, or unknown.
// Unknown usage has no cost row: there is nothing to price, and a number there would read as a known zero.
// `inFlight` is set for the reservation of a run that is still open: the call that holds it has not ended.
export function UsageRows({ usage, runtime, inFlight = false }: { usage: Usage; runtime?: number; inFlight?: boolean }) {
  const status = usage.usage_status;
  return <>
    <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-2 text-sm">
      {status === 'UNKNOWN' ? <Fact term="Tokenverbrauch">Tokenverbrauch unbekannt</Fact> : <>
        {(status === 'REPORTED' || status === 'PARTIAL') && <>
          <Fact term={status === 'PARTIAL' ? 'Gemeldete Eingabetoken' : 'Eingabetoken'}>{number(usage.reported_input_tokens)}</Fact>
          <Fact term={status === 'PARTIAL' ? 'Gemeldete Ausgabetoken' : 'Ausgabetoken'}>{number(usage.reported_output_tokens)}</Fact>
        </>}
        {(status === 'RESERVED' || status === 'PARTIAL') && <>
          <Fact term={status === 'PARTIAL' ? 'Konservativ erfasste Eingabetoken' : 'Reservierte Eingabetoken'}>{number(usage.input_tokens)}</Fact>
          <Fact term={status === 'PARTIAL' ? 'Konservativ erfasste Ausgabetoken' : 'Reservierte Ausgabetoken'}>{number(usage.output_tokens)}</Fact>
        </>}
      </>}
      {runtime !== undefined && <Fact term="Laufzeit">{Math.round(runtime).toLocaleString('de-DE')} s</Fact>}
      {status !== 'UNKNOWN' && <Fact term={status === 'REPORTED' ? 'Geschätzte Kosten' : 'Konservative Kostenschätzung'}>{usage.estimated_cost_usd === null ? 'kein Preis bekannt' : `${Number(usage.estimated_cost_usd).toLocaleString('de-DE', {minimumFractionDigits:2, maximumFractionDigits:6})} USD`}</Fact>}
    </dl>
    {status === 'RESERVED' && <p className="text-sm text-muted-foreground">{inFlight
      ? 'Reserviert für den Aufruf, der gerade läuft. Nach dessen Abschluss wird der Verbrauch der Stufe zugeordnet.'
      : 'Der tatsächliche Tokenverbrauch ist noch nicht bekannt. Die Reservierung bleibt vorsorglich im Budget erfasst.'}</p>}
    {status === 'PARTIAL' && <p className="text-sm text-muted-foreground">Anbieterangaben liegen nur teilweise vor. Die konservativ erfassten Werte enthalten auch den weiterhin reservierten Anteil.</p>}
  </>;
}

export function Block({ id, title, model, children }: { id: string; title: string; model?: string; children: ReactNode }) {
  return <div role="group" aria-labelledby={id} className="min-w-0 grid gap-2 [&>*]:!my-0">
    <h4 id={id} className="text-sm font-semibold">{title}</h4>
    {model && <p className="text-sm"><BreakableText>{model}</BreakableText></p>}
    {children}
  </div>;
}

export function DeclarationRunBudget({ runs }: { runs: Run[] }) {
  if (!runs.length) return null;
  return <section className="card grid gap-4 [&>*]:!my-0 p-5 sm:p-6 min-w-0" aria-labelledby="declaration-run-budget-heading">
    <h2 id="declaration-run-budget-heading">Verbrauch je Importlauf</h2>
    <p className="text-sm text-muted-foreground">Anbieterangaben und vorsorglich reservierte Token werden getrennt ausgewiesen. Das Einlesen der Seiten und das Extrahieren der Informationen sind je Lauf getrennt aufgeführt. Die Laufzeit stammt aus dem jeweiligen Lauf. Bekannte Kosten sind Schätzungen in USD; die Abrechnung erfolgt beim Anbieter.</p>
    {runs.map((run, index) => <div key={run.id} className="border-t pt-4 min-w-0 grid gap-4 [&>*]:!my-0">
      <h3>Lauf {index + 1}</h3>
      {run.stages.length === 0 && <p className="text-sm"><BreakableText>{run.model}</BreakableText></p>}
      {run.stages.map(stage => <Block key={stage.stage} id={`${run.id}-${stage.stage}`} title={STAGE_TITLES[stage.stage]} model={stage.model}>
        <UsageRows usage={stage} />
      </Block>)}
      {run.unassigned && <Block id={`${run.id}-unassigned`} title="Nicht zugeordnet">
        <UsageRows usage={{ ...run.unassigned, usage_status: 'RESERVED', reported_input_tokens: null, reported_output_tokens: null }} inFlight={!run.closed} />
      </Block>}
      {run.stages.length > 0 || run.unassigned
        ? <Block id={`${run.id}-total`} title="Gesamt"><UsageRows usage={run} runtime={run.runtime_seconds} /></Block>
        : <UsageRows usage={run} runtime={run.runtime_seconds} />}
    </div>)}
  </section>;
}
