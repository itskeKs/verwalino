import type { wegSettlementContext } from "../lib/wegSettlementContext";

export function WegSettlementContext({ context, status }: { context: ReturnType<typeof wegSettlementContext>; status: string }) {
  return <section className="card settlement-context" aria-label="Abrechnungskontext">
    <dl>
      <dt>WEG-Objekt</dt><dd>{context.property}</dd>
      <dt>Abrechnungszeitraum</dt><dd>{context.period}</dd>
      <dt>Einheit</dt><dd>{context.unit}</dd>
      <dt>Eigentümer</dt><dd>{context.owner}</dd>
      <dt>Status</dt><dd>{status}</dd>
    </dl>
  </section>;
}
