import { ListState } from "./ui/list-state";
import { useEffect, useRef, useState } from "react";
import { getCostEntry, listInvoiceDocuments } from "../api/endpoints";
import type { CostEntry, InvoiceDocument, SettlementLine } from "../api/types";
import type { settlementContext } from "../lib/settlementContext";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { BreakableText } from "./ui/BreakableText";
import { FileName } from "./ui/file-name";

export function SettlementCostEvidence({ entryId, line, context, onClose }: { entryId: string; line: SettlementLine; context: ReturnType<typeof settlementContext>; onClose: () => void }) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [evidence, setEvidence] = useState<{ entry: CostEntry; documents: InvoiceDocument[] } | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    heading.current?.focus();
    let active = true;
    Promise.all([getCostEntry(entryId), listInvoiceDocuments(entryId)])
      .then(([entry, documents]) => { if (active) setEvidence({ entry, documents }); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [entryId]);
  return <section className="card settlement-context" aria-label="Kostenposition und Beleg">
    <h3 ref={heading} tabIndex={-1}>Kostenposition und Beleg</h3>
    <p><strong><BreakableText>{`${context.tenant} · ${context.unit}`}</BreakableText></strong><br /><BreakableText>{context.property}</BreakableText><br />{context.period}</p>
    <p><strong><BreakableText>{line.label}</BreakableText></strong></p>
    <dl>
      <dt>Gesamtkosten der Abrechnung</dt><dd className="tabular-nums">{line.total_amount != null ? formatMoney(centsFromDecimal(line.total_amount)) : "—"}</dd>
      <dt>Zeitanteil</dt><dd>{line.time_share_days != null && line.time_share_total_days != null ? `${line.time_share_days} / ${line.time_share_total_days} Tage` : "—"}</dd>
      <dt>Mieteranteil</dt><dd className="tabular-nums">{formatMoney(centsFromDecimal(line.amount))}</dd>
      {evidence && <>
        <dt>Bruttobetrag der Kostenposition</dt><dd className="tabular-nums">{formatMoney(centsFromDecimal(evidence.entry.gross_amount))}</dd>
        <dt>Leistungszeitraum</dt><dd>{formatDate(evidence.entry.service_period_from)} bis {formatDate(evidence.entry.service_period_to)}</dd>
        {evidence.entry.document_number && <><dt>Belegnummer</dt><dd><BreakableText>{evidence.entry.document_number}</BreakableText></dd></>}
      </>}
    </dl>
    <ListState loading={!failed && !evidence} error={failed ? "Kostenposition und Belege konnten nicht geladen werden." : null} empty={null} />
    {evidence && <>
      <h4>Verknüpfte Belege</h4>
      {evidence.documents.length === 0 ? <ListState loading={false} error={null} empty="Keine Belege verknüpft." /> : <ul className="grid gap-2">{evidence.documents.map(doc => <li key={doc.id}>
        <a className="link" href={`/belege/${doc.id}`} target="_blank" rel="noreferrer" aria-label={doc.original_filename ?? "Beleg"}><FileName name={doc.original_filename ?? "Beleg"} /></a> · Version {doc.version}
      </li>)}</ul>}
      <a className="link" href={`/kosten/${entryId}`} target="_blank" rel="noreferrer">Kostenposition öffnen (neuer Tab)</a>
    </>}
    <div className="actions"><button type="button" className="btn" onClick={onClose}>Zurück zur Kostenaufstellung</button></div>
  </section>;
}
