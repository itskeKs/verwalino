import { type ReactNode, useState } from "react";
import { api } from "../api/client";
import { formatDate } from "../lib/format";
import type { ExceededLimit } from "../lib/importCapacity";
import { ImportCapacityNotice } from "./ImportCapacityNotice";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Notice } from "./ui/notice";
import { BreakableText } from "./ui/BreakableText";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "./ui/dialog";

import { lifecycleChanged } from "../api/organizationLifecycle";

interface Preview {
  organization_name: string;
  notice: string;
  retention: {
    retained: Record<string, { count: number; until: string; basis: string }>;
    erased: { person: number };
    erased_fields: string[];
  };
}
const labels: Record<string, string> = {
  audit_event: "Änderungsnachweise", cost_entry: "Bestätigte Kosten", payment: "Gebuchte Zahlungen",
  invoice_document: "Rechnungsoriginale", settlement_run: "Finalisierte Abrechnungen", settlement_line: "Abrechnungspositionen",
  economic_plan: "Finalisierte Wirtschaftspläne", economic_plan_line: "Planpositionen", dunning_notice: "Ausgestellte Mahnungen",
  attachment: "Gespeicherte Anhänge", letter_document: "Ausgestellte Schreiben", document_ref: "Originalnachweise",
  property_document: "Objektunterlagen", mandate_document: "Mandatsunterlagen", person: "Gebundene Personenstammdaten",
  property: "Erforderliche Objektdaten", unit: "Erforderliche Einheiten", user: "Pseudonymisierte Nutzerkennungen",
  bank_account: "Erforderliche Bankkonten", lease_agreement: "Erforderliche Mietverträge", tenant_profile: "Mieterzuordnungen",
  owner_profile: "Eigentümerzuordnungen", vendor: "Lieferantenzuordnungen", ownership_history: "Eigentumsnachweise",
};

const OTHER_RECORDS = "Weitere historische Nachweise";

/** What the preview keeps: one line per labelled entity, the unlabelled ones summed per deadline, so that no two lines read alike. */
function retentionLines(retained: Preview["retention"]["retained"]): { key: string; label: string; count: number; until: string }[] {
  const lines: { key: string; label: string; count: number; until: string }[] = [];
  const others = new Map<string, number>();
  for (const [entity, row] of Object.entries(retained)) {
    if (labels[entity]) lines.push({ key: entity, label: labels[entity], count: row.count, until: row.until });
    else others.set(row.until, (others.get(row.until) ?? 0) + row.count);
  }
  for (const [until, count] of [...others].sort(([a], [b]) => a.localeCompare(b))) lines.push({ key: `${OTHER_RECORDS}:${until}`, label: OTHER_RECORDS, count, until });
  return lines;
}

function anonymizedPersons(count: number): string {
  if (count === 0) return "Keine Person wird";
  return count === 1 ? "1 Person wird" : `${count.toLocaleString("de-DE")} Personen werden`;
}

export function OrganizationDeletion({ changed, download, exporting, exportFeedback, exceeded }: {
  changed: () => void;
  download: () => Promise<void>;
  exporting: boolean;
  exportFeedback: ReactNode;
  exceeded: ExceededLimit[] | null;
}) {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [exportRequested, setExportRequested] = useState(false);
  async function request() {
    setBusy(true); setError(null);
    setExportRequested(false);
    try { setPreview(await api.post<Preview>("/api/organizations/deletion")); setName(""); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Die Vorschau konnte nicht geladen werden."); }
    finally { setBusy(false); }
  }
  async function confirm() {
    if (!preview || name !== preview.organization_name || busy) return;
    setBusy(true); setError(null);
    try {
      await api.post("/api/organizations/deletion/confirm", { organization_name: name });
      setPreview(null); changed(); lifecycleChanged();
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Die Löschung konnte nicht bestätigt werden."); }
    finally { setBusy(false); }
  }
  return <>
    <div className="actions"><Button type="button" variant="destructive" disabled={busy} onClick={() => void request()}>Organisation löschen</Button></div>
    {error && !preview && <Notice tone="error">{error}</Notice>}
    <Dialog open={preview !== null} onOpenChange={open => { if (!open && !busy) setPreview(null); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto transition-none">
        <DialogHeader><DialogTitle>Organisation löschen</DialogTitle><DialogDescription>Prüfen Sie die Aufbewahrung und sichern Sie Ihre Daten vor der Bestätigung.</DialogDescription></DialogHeader>
        {preview && <div className="grid gap-4 [&>*]:!my-0">
          <p>{preview.notice}</p>
          <Notice tone="warning">
            <div className="grid gap-2 [&>*]:!my-0">
              <p><strong>Wir empfehlen dringend einen frischen Export, bevor Sie die Löschung bestätigen.</strong></p>
              <div className="actions"><Button type="button" variant="outline" disabled={exporting || busy} onClick={() => { setExportRequested(true); void download(); }}>{exporting ? "Export wird vorbereitet …" : "Jetzt frischen Export erstellen"}</Button></div>
              {exportRequested && exportFeedback}
              <ImportCapacityNotice limits={exceeded} bare />
            </div>
          </Notice>
          <div className="grid gap-2 [&>*]:!my-0">
            <h3>Aufbewahrungspflichtige Unterlagen</h3>
            <ul className="grid gap-2 break-words [&>*]:!my-0">
              {retentionLines(preview.retention.retained).map(line => <li key={line.key}>{line.label}: {line.count.toLocaleString("de-DE")} {line.count === 1 ? "Datensatz" : "Datensätze"}, aufzubewahren bis {formatDate(line.until)}</li>)}
            </ul>
          </div>
          <p>{anonymizedPersons(preview.retention.erased.person)} ohne laufende Aufbewahrungspflicht anonymisiert. Stammdaten mit laufender Frist bleiben unter Verarbeitungseinschränkung erhalten. Nutzerkontakte und Anmeldedaten werden gelöscht.</p>
          <ul className="grid list-disc gap-2 pl-5 [&>*]:!my-0">{preview.retention.erased_fields.map(field => <li key={field}>{field}</li>)}</ul>
          <p>Nach der Bestätigung beginnt eine siebentägige Widerrufsfrist. Ihre Organisation ist währenddessen schreibgeschützt. Sie können die Löschung in dieser Frist widerrufen.</p>
          <div className="grid gap-2 [&>*]:!my-0">
            <label className="select-caption-stack">Organisationsname zur Bestätigung<Input value={name} onChange={event => setName(event.target.value)} autoComplete="off" /></label>
            <p className="muted break-words">Bitte geben Sie „<BreakableText>{preview.organization_name}</BreakableText>“ exakt ein.</p>
          </div>
          {error && <Notice tone="error">{error}</Notice>}
          <div className="actions"><Button type="button" disabled={busy} onClick={() => setPreview(null)}>Abbrechen</Button><Button type="button" variant="destructive" disabled={busy || exporting || name !== preview.organization_name} onClick={() => void confirm()}>Löschung bestätigen</Button></div>
        </div>}
      </DialogContent>
    </Dialog>
  </>;
}
