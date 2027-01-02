import { keyTerm, keyValue } from "../lib/utils";
import { Link } from "react-router-dom";
import { BreakableText } from "./ui/BreakableText";
import type { settlementContext } from "../lib/settlementContext";

export function SettlementContext({ context, propertyId }: { context: ReturnType<typeof settlementContext>; propertyId?: string }) {
  return <section className="card settlement-context" aria-label="Abrechnungskontext">
    <dl>
      <dt className={keyTerm}>Mieter</dt><dd className={keyValue}><BreakableText>{context.tenant}</BreakableText></dd>
      <dt className={keyTerm}>Objekt</dt><dd className={keyValue}>{propertyId ? <Link className="link" to={`/objekte/${propertyId}`}><span><BreakableText>{context.property}</BreakableText></span></Link> : <BreakableText>{context.property}</BreakableText>}</dd>
      <dt className={keyTerm}>Einheit</dt><dd className={keyValue}><BreakableText>{context.unit}</BreakableText></dd>
      <dt className={keyTerm}>Mietverhältnis</dt><dd className={keyValue}>{context.occupancy}</dd>
      <dt className={keyTerm}>Abrechnungszeitraum</dt><dd className={keyValue}>{context.period}</dd>
    </dl>
  </section>;
}
