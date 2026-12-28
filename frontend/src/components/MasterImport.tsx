import { Notice } from "./ui/notice";
import { DataTable } from "./ui/table";
import { masterImportLabel, managementLabel, usageLabel } from "../lib/domainLabels";
import { areaDecimal, formatDecimal } from "../lib/format";
import { keyTerm } from "../lib/utils";
import { FileField } from "./ui/file-field";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { ApiError, errorMessage } from "../api/client";
import { countOf } from "../lib/format";
import {
  applyMasterImport, previewMasterImport, readMasterImportFile,
  type MasterImportApplyInput, type MasterImportInput, type MasterImportPreview,
  type MasterImportResult, type MasterImportCounts,
} from "../api/masterImport";
import { BreakableText } from "./ui/BreakableText";

// The file format of backend/app/services/master_import_service.py (FIELDS, KIND_FIELDS, the required fields and LIMITS). The names are the
// header of the file and stay as they are; the text says in German which kind of row fills the column and which values it takes.
const CSV_COLUMNS: readonly (readonly [name: string, text: ReactNode])[] = [
  ["kind", <>Art der Zeile, in jeder Zeile Pflicht: <code>property</code> (Objekt), <code>unit</code> (Einheit) oder <code>person</code> (Person oder Firma, angelegt als Kontakt).</>],
  ["key", <>Schlüssel der Zeile, in jeder Zeile Pflicht: höchstens 255 Zeichen, in der Datei nur einmal. Einheiten verweisen mit <code>property_key</code> darauf.</>],
  ["property_key", <>Nur Einheiten, Pflicht: der <code>key</code> eines Objekts aus dieser Datei oder die UUID eines vorhandenen Objekts.</>],
  ["name", "Nur Objekte, Pflicht: Name des Objekts."],
  ["street", "Objekte und Kontakte: Straße mit Hausnummer."],
  ["zip_code", "Objekte und Kontakte: Postleitzahl mit fünf Ziffern, zum Beispiel 12345."],
  ["city", "Objekte und Kontakte: Ort."],
  ["management_type", <>Nur Objekte, Pflicht: <code>MIET</code> (Mietobjekt), <code>WEG</code>, <code>SEV</code> oder <code>MISCH</code> (Mischobjekt).</>],
  ["number", "Nur Einheiten, Pflicht: Nummer der Einheit, höchstens 50 Zeichen."],
  ["area", "Nur Einheiten: Fläche in m² mit Komma oder Punkt, höchstens zwei Nachkommastellen und ohne Tausendertrennzeichen, zum Beispiel 60,25."],
  ["heated_area", <>Nur Einheiten: beheizte Fläche in m², im selben Format wie <code>area</code>.</>],
  ["usage_type", <>Nur Einheiten, Pflicht: <code>WOHNUNG</code>, <code>GEWERBE</code>, <code>STELLPLATZ</code> oder <code>SONSTIGE</code>.</>],
  ["first_name", "Nur Kontakte: Vorname."],
  ["last_name", "Nur Kontakte, Pflicht: Nachname."],
  ["email", "Nur Kontakte: E-Mail-Adresse, höchstens 320 Zeichen."],
  ["phone", "Nur Kontakte: Telefonnummer, höchstens 50 Zeichen."],
  ["company_name", "Nur Kontakte: Firma."],
];
const CSV_HEADER = CSV_COLUMNS.map(([name]) => name).join(";");
const KINDS = ["property", "unit", "person"];

/** The kind of a row as the preview shows it: a known kind in German, a word the file made up as typed. */
function kindLabel(kind: string) {
  return KINDS.includes(kind) ? masterImportLabel(kind) : kind ? `„${kind}“` : "—";
}

/** What the user typed for a row, as the preview read it: the name of an object, the number of a unit, the name of a contact. */
function rowName(kind: string, values: Record<string, string> | undefined) {
  if (!values) return null;
  if (kind === "property") return values.name || null;
  if (kind === "unit") return values.number ? `${masterImportLabel("number")} ${values.number}` : null;
  return [values.first_name, values.last_name].filter(Boolean).join(" ") || values.company_name || null;
}

function countsText(counts: MasterImportCounts) {
  return `${countOf(counts.properties, "Objekt", "Objekte")} · ${countOf(counts.units, "Einheit", "Einheiten")} · ${countOf(counts.persons, "Kontakt", "Kontakte")}`;
}

export function MasterImport({ onImported }: { onImported: () => void }) {
  const { session } = useAuth();
  const isWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [csvText, setCsvText] = useState<string | null>(null);
  const [withAudience, setWithAudience] = useState(false);
  const [reason, setReason] = useState("");
  const [preview, setPreview] = useState<MasterImportPreview | null>(null);
  const [result, setResult] = useState<MasterImportResult | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState<"file" | "preview" | "apply" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uncertain, setUncertain] = useState(false);
  const [applyStarted, setApplyStarted] = useState(false);
  const generation = useRef(0);
  const busyRef = useRef(false);
  const request = useRef<AbortController | null>(null);
  const previewInput = useRef<MasterImportInput | null>(null);
  const pendingApply = useRef<MasterImportApplyInput | null>(null);

  useEffect(() => () => {
    generation.current += 1;
    request.current?.abort();
  }, []);

  function invalidate() {
    generation.current += 1;
    request.current?.abort();
    request.current = null;
    busyRef.current = false;
    pendingApply.current = null;
    previewInput.current = null;
    setBusy(null);
    setPreview(null);
    setResult(null);
    setConfirmed(false);
    setError(null);
    setUncertain(false);
    setApplyStarted(false);
    return generation.current;
  }

  async function selectFile(file: File | undefined) {
    const current = invalidate();
    setCsvText(null);
    if (!file) return;
    busyRef.current = true;
    setBusy("file");
    try {
      const text = await readMasterImportFile(file);
      if (generation.current === current) setCsvText(text);
    } catch (failure) {
      if (generation.current === current) setError(errorMessage(failure));
    } finally {
      if (generation.current === current) { busyRef.current = false; setBusy(null); }
    }
  }

  const audienceValid = !withAudience || (session?.role === "OWNER_ADMIN" && !!reason.trim());

  async function loadPreview() {
    if (!isWrite || busyRef.current || csvText === null || !audienceValid || pendingApply.current) return;
    const current = invalidate();
    const controller = new AbortController();
    request.current = controller;
    busyRef.current = true;
    setBusy("preview");
    const input: MasterImportInput = {
      csv_text: csvText,
      data_audience: withAudience && session?.role === "OWNER_ADMIN" ? {
        label: "CSV-Stammdatenimport", reason: reason.trim(), grants: [{
          user_id: session.user_id, capabilities: ["read", "prepare", "export"], reason: reason.trim(),
        }],
      } : null,
    };
    try {
      const response = await previewMasterImport(input, controller.signal);
      if (generation.current !== current || controller.signal.aborted) return;
      previewInput.current = input;
      setPreview(response);
    } catch (failure) {
      if (generation.current === current && !controller.signal.aborted) setError(errorMessage(failure));
    } finally {
      if (generation.current === current) { busyRef.current = false; setBusy(null); }
    }
  }

  async function apply() {
    if (!isWrite || busyRef.current || !confirmed || !preview || preview.errors.length || !preview.rows.length || !previewInput.current || result) return;
    // Keep this exact request after a lost/5xx reply: the server may already have committed it.
    const input = pendingApply.current ?? {
      ...previewInput.current, expected_digest: preview.source_digest, request_id: crypto.randomUUID(),
    };
    pendingApply.current = input;
    setApplyStarted(true);
    const current = generation.current;
    const controller = new AbortController();
    request.current = controller;
    busyRef.current = true;
    setBusy("apply");
    setError(null);
    setUncertain(false);
    try {
      const response = await applyMasterImport(input, controller.signal);
      if (generation.current !== current || controller.signal.aborted) return;
      setResult(response);
    } catch (failure) {
      if (generation.current === current && !controller.signal.aborted) {
        setError(errorMessage(failure));
        setUncertain(!(failure instanceof ApiError) || failure.status >= 500);
      }
      return;
    } finally {
      if (generation.current === current) { busyRef.current = false; setBusy(null); }
    }
    if (generation.current === current && !controller.signal.aborted) onImported();
  }

  function resultPath(row: MasterImportResult["rows"][number]): string | null {
    if (row.kind === "property") return `/objekte/${row.id}`;
    if (row.kind === "person") return `/personen/${row.id}`;
    const propertyKey = preview?.rows.find(item => item.kind === "unit" && item.key === row.key)?.values.property_key;
    const propertyId = result?.rows.find(item => item.kind === "property" && item.key === propertyKey)?.id ?? propertyKey;
    return propertyId ? `/objekte/${propertyId}/einheiten/${row.id}` : null;
  }

  if (!isWrite) return null;
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="CSV-Stammdatenimport">
    <h2>CSV-Stammdatenimport</h2>
    <p>Neue Objekte, Einheiten und Kontakte anlegen. Bestehende Daten bleiben unverändert.
      Kontakte erhalten keine Profile, Mietverträge oder Objektfreigaben.</p>
    <div className="actions"><a className="btn btn--primary" href="/api/properties/import/template.csv" download="master-data-template.csv">CSV-Vorlage herunterladen</a></div>
    <p>Die Vorlage enthält die Kopfzeile und je eine Beispielzeile für ein Objekt, eine Einheit und einen Kontakt. Ersetzen Sie die Beispiele durch Ihre Daten und lassen Sie die Kopfzeile unverändert.</p>
    <ul className="grid gap-2">
      <li>UTF-8 mit oder ohne BOM, höchstens 256 KiB und 500 Datenzeilen. Spalten mit Semikolon trennen.</li>
      <li>Jeden Schlüssel nur einmal vergeben. Jede Zeile füllt nur die Spalten ihrer Art; die übrigen bleiben leer.</li>
      <li>Für Einheiten den Objektschlüssel oder die UUID eines vorhandenen Objekts angeben. Bei Kontakten bleibt das Feld leer.</li>
      <li>Flächen mit Komma oder Punkt und ohne Tausendertrennzeichen eingeben.</li>
    </ul>
    <h3>Spalten der Datei</h3>
    <DataTable aria-label="CSV-Spalten">
      <tbody>{CSV_COLUMNS.map(([name, text]) => <tr key={name}><th scope="row"><code>{name}</code></th><td>{text}</td></tr>)}</tbody>
    </DataTable>
    <details><summary>CSV-Kopfzeile anzeigen</summary><code style={{ overflowWrap: "anywhere" }}>{CSV_HEADER}</code></details>
    <FileField caption="CSV-Datei" accept=".csv,text/csv" onChange={event => void selectFile(event.target.files?.[0])} />
    {session?.role === "OWNER_ADMIN" && <fieldset>
      <legend>Datenfreigabe für neue Objekte</legend>
      <label className="choice-hang">
        <input type="checkbox" checked={withAudience} disabled={busy === "file"} onChange={event => { invalidate(); setWithAudience(event.target.checked); }} />
        <span>Datenbereich anlegen und mir Lesen, Bearbeiten und Exportieren erlauben</span>
      </label>
      {withAudience && <label>Begründung der Freigabe *
        <input required maxLength={2000} value={reason} disabled={busy === "file"} onChange={event => { invalidate(); setReason(event.target.value); }} />
      </label>}
      <p className="muted">Nur nach ausdrücklicher Auswahl für neue Objekte; keine automatische Freigabe für Kontakte oder bestehende Objekte.
        Weitere Teamfreigaben unter Gebäudedaten-Rechte einrichten. Für Echtdaten kann der Server eine Datenfreigabe verlangen.</p>
    </fieldset>}
    {session?.role === "CLERK" && <p className="muted">Keine administrative Selbstfreigabe. Für Echtdaten kann eine durch die Administration eingerichtete Datenfreigabe erforderlich sein.</p>}
    <p>Änderungen an Datei oder Datenfreigabe verwerfen Vorschau und Wiederholungsschlüssel. Bei unklarem Importausgang zuerst denselben Import erneut versuchen, statt die Eingaben zu ändern.</p>
    <div className="actions"><button type="button" className="btn" disabled={!!busy || csvText === null || !audienceValid || applyStarted || !!result} onClick={() => void loadPreview()}>Vorschau prüfen</button></div>
    {busy && <p role="status">{busy === "file" ? "CSV-Datei wird gelesen…" : busy === "preview" ? "Vorschau wird geprüft…" : "Import läuft…"}</p>}
    {error && <Notice tone="error"><p>{error}</p>
      {uncertain && <p>Der Importausgang ist unklar. Erneut versuchen verwendet dieselbe Anfrage und denselben Wiederholungsschlüssel; es wird kein zweiter Import gestartet.</p>}
    </Notice>}
    {preview && !result && <section className="grid min-w-0 gap-4 [&>*]:!my-0" aria-label="Importvorschau">
      <h3>Vorschau</h3><p>{countsText(preview.counts)}</p>
      <DataTable aria-label="CSV-Vorschau">
        <thead><tr><th>Zeile</th><th>Art</th><th>Schlüssel</th><th>Werte</th></tr></thead>
        <tbody>{preview.rows.map(row => <tr key={`${row.line}-${row.kind}-${row.key}`}>
          <td>{row.line}</td><td><BreakableText>{kindLabel(row.kind)}</BreakableText></td><td><BreakableText>{row.key}</BreakableText></td>
          <td><dl className="grid gap-2 [&>*]:!my-0">{Object.entries(row.values).filter(([field, value]) => value && field !== "kind" && field !== "key").map(([field, value]) => <div key={field} className="grid gap-1.5"><dt className={keyTerm}>{masterImportLabel(field)}</dt>
            <dd><BreakableText>{field === "management_type" ? managementLabel(value) : field === "usage_type" ? usageLabel(value)
              : (field === "area" || field === "heated_area") && value ? formatDecimal(areaDecimal(value)) : value}</BreakableText></dd></div>)}</dl></td>
        </tr>)}</tbody>
      </DataTable>
      {preview.errors.length > 0 ? <section className="grid gap-4 [&>*]:!my-0" aria-label="Zeilenfehler"><h3>Zeilenfehler</h3>
        <ul className="grid gap-2">{preview.errors.map((row, index) => <li key={index}>Zeile {row.line} · {masterImportLabel(row.field)}: {row.message}</li>)}</ul>
        <p>Bitte die CSV-Datei korrigieren und erneut auswählen. Import ist bei Zeilenfehlern gesperrt.</p>
      </section> : preview.rows.length > 0 ? <>
        <label className="choice-hang">
          <input type="checkbox" checked={confirmed} disabled={busy === "apply"} onChange={event => setConfirmed(event.target.checked)} />
          <span>Ich bestätige, dass die geprüften CSV-Zeilen als neue Stammdaten importiert werden sollen.</span>
        </label>
        <div className="actions"><button type="button" className="btn btn--primary" disabled={!confirmed || !!busy} onClick={() => void apply()}>
          {applyStarted ? "Import erneut versuchen" : "Stammdaten importieren"}
        </button></div>
      </> : <p>Keine importierbaren Zeilen vorhanden.</p>}
    </section>}
    {result && <section className="grid gap-4 [&>*]:!my-0" aria-label="Importergebnis"><h3>Import abgeschlossen</h3><p>{countsText(result.counts)}</p>
      <ul className="grid gap-2">{result.rows.map(row => {
        const path = resultPath(row);
        const name = rowName(row.kind, preview?.rows.find(item => item.kind === row.kind && item.key === row.key)?.values);
        const label = `${masterImportLabel(row.kind)} ${row.key}${name ? ` · ${name}` : ""}`;
        return <li key={`${row.kind}-${row.key}`}>Zeile {row.line} · {path ? <Link to={path}><BreakableText>{label}</BreakableText></Link> : <BreakableText>{label}</BreakableText>}</li>;
      })}</ul>
    </section>}
  </section>;
}
