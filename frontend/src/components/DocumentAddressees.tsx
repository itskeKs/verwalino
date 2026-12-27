import type { DocumentAddressee } from "../api/types";
import { formatDate } from "../lib/format";
import { BreakableText } from "./ui/BreakableText";

export function DocumentAddressees({ addressees }: { addressees?: DocumentAddressee[] }) {
  if (!addressees?.length) return null;
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Dokumentempfänger">
    <h2>Dokumentempfänger</h2>
    {addressees.map(a => <p key={`${a.unit_id}-${a.owner_profile_id}`}>
      <strong>Einheit <BreakableText>{a.unit_number}</BreakableText>: <BreakableText>{a.owner_name}</BreakableText></strong><br />
      Eigentümer am {formatDate(a.key_date)}
    </p>)}
  </section>;
}
