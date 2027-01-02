import { Link } from "react-router-dom";
import { canWriteWegStatement, type wegSettlementContext } from "../lib/wegSettlementContext";
import { BreakableText } from "./ui/BreakableText";

type Context = ReturnType<typeof wegSettlementContext>;

/** A value that is not chosen yet (the creation form) has no row; one that is unknown reads „—“. */
export function WegSettlementContext({ context, status }: { context: Pick<Context, "property"> & Partial<Context>; status: string }) {
  return <section className="card grid gap-4 settlement-context [&>*]:!my-0" aria-label="Abrechnungskontext">
    <dl>
      <dt>WEG-Objekt</dt><dd><BreakableText>{context.property}</BreakableText></dd>
      {context.period !== undefined && <><dt>Abrechnungszeitraum</dt><dd>{context.period}</dd></>}
      {context.unit !== undefined && <><dt>Einheit</dt><dd><BreakableText>{context.unit}</BreakableText></dd></>}
      {context.owner !== undefined && <><dt>Eigentümer</dt><dd><BreakableText>{context.owner}</BreakableText></dd></>}
      <dt>Status</dt><dd>{status}</dd>
    </dl>
  </section>;
}

export function WegActionStep({ code, role }: { code: string | null; role?: string }) {
  if (code === "SCOPE_ACCOUNT_UNCLASSIFIED" && role === "OWNER_ADMIN") {
    return <div><Link className="btn" to="/bankkonten">Zu den Bankkonten</Link></div>;
  }
  if (code === "SCOPE_INPUTS_UNCLASSIFIED" && role === "OWNER_ADMIN") {
    return <div><Link className="btn" to="/berechtigungen/bestand">Bestand prüfen</Link></div>;
  }
  if (code === "financial_inputs_incomplete" && canWriteWegStatement(role)) {
    return <div><button className="btn" onClick={() =>
      document.querySelector<HTMLElement>('[aria-label="Datengrundlage bestätigen"] textarea')?.focus()
    }>Zur Datengrundlage</button></div>;
  }
  return null;
}
