import { Link } from "react-router-dom";
import type { settlementContext } from "../lib/settlementContext";

export function SettlementContext({ context, propertyId }: { context: ReturnType<typeof settlementContext>; propertyId?: string }) {
  return <section className="card settlement-context" aria-label="Abrechnungskontext">
    <dl>
      <dt>Mieter</dt><dd>{context.tenant}</dd>
      <dt>Objekt</dt><dd>{propertyId ? <Link className="link" to={`/objekte/${propertyId}`}>{context.property}</Link> : context.property}</dd>
      <dt>Einheit</dt><dd>{context.unit}</dd>
      <dt>Mietverhältnis</dt><dd>{context.occupancy}</dd>
      <dt>Abrechnungszeitraum</dt><dd>{context.period}</dd>
    </dl>
  </section>;
}
