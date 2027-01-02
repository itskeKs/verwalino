import { useEffect, useState } from "react";
import { api } from "../api/client";
import { formatDateTime } from "../lib/format";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";

type Assent = { document: string; version: string; assented_at: string; admin_name: string };

const DOCUMENT_LABELS: Record<string, string> = {
  TERMS: "Nutzungsbedingungen",
  AV: "Auftragsverarbeitungsvertrag",
};

export function LegalAssentsSection() {
  const [assents, setAssents] = useState<Assent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get<Assent[]>("/api/organizations/legal-assents").then(
      (rows) => setAssents(rows),
      () => setError("Die Zustimmungen konnten nicht geladen werden."),
    );
  }, []);
  return <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="legal-assents-heading">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2 id="legal-assents-heading">Rechtliches</h2>
      <p className="muted">Welche Versionen Ihre Organisation akzeptiert hat, wann und durch wen. Diese Angaben sind nur zur Ansicht.</p>
    </div>
    <ListState flush loading={!assents && !error} error={error} empty={assents?.length === 0 ? "Keine Zustimmungen aufgezeichnet." : null} />
    {assents && assents.length > 0 && <ul className="grid gap-2 [&>*]:!my-0">
      {assents.map((assent) => <li key={assent.document}>
        <strong>{DOCUMENT_LABELS[assent.document] ?? "Unbekanntes Dokument"}</strong>
        {" — Version "}<BreakableText>{assent.version}</BreakableText>{", bestätigt am "}
        {formatDateTime(assent.assented_at)}
        {" durch "}<BreakableText>{assent.admin_name}</BreakableText>
      </li>)}
    </ul>}
  </section>;
}
