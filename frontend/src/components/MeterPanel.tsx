import { Notice } from "./ui/notice";
import { ListState } from "./ui/list-state";
import { DataTable } from "./ui/table";
import { DateField } from "./ui/date-field";
import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import { createMeter, createMeterReading, listMeterReadings, listMeters, updateMeter } from "../api/endpoints";
import type { Meter, MeterReading } from "../api/types";
import { canonicalValue, headerRow } from "../lib/utils";
import { ApiError } from "../api/client";
import { formatDate, formatDecimal } from "../lib/format";
import { useFormOpener } from "./openForm";
import { meterTypeLabel } from "../lib/domainLabels";
import { BreakableText } from "./ui/BreakableText";

interface MeterPanelProps { propertyId: string; unitId?: string; canWrite: boolean }
type FormKind = "create" | "edit" | "reading" | null;
type MeterField = "number" | "type" | "location";
const emptyMeter = { number: "", type: "", location: "" };
/** The meter fields in the order of the form, with the length the API accepts. */
const METER_LIMITS = [["number", "Zählernummer", 100], ["type", "Zählertyp", 50], ["location", "Standort", 255]] as const;
const emptyReading = { date: "", value: "", period: "" };

function scaled(input: string): bigint | null {
  const value = canonicalValue(input);
  return value === null ? null : BigInt(value.replace(".", ""));
}
function display(input: string): string {
  const value = canonicalValue(input);
  return value === null ? "Ablesungen prüfen" : formatDecimal(value);
}
/** What is wrong with a meter's texts, and in which fields: a missing entry is named alone, a length only where it is exceeded. */
function meterRefusal(entries: typeof emptyMeter): { fields: MeterField[]; message: string } | null {
  const missing = [!entries.number.trim() && "number", !entries.type.trim() && "type"].filter(Boolean) as MeterField[];
  if (missing.length) return { fields: missing, message: missing.length === 2 ? "Bitte geben Sie Zählernummer und Zählertyp an."
    : `Bitte geben Sie ${missing[0] === "number" ? "die Zählernummer" : "den Zählertyp"} an.` };
  const long = METER_LIMITS.filter(([field, , limit]) => (field === "location" ? entries[field] : entries[field].trim()).length > limit);
  if (!long.length) return null;
  const parts = long.map(([, name, limit], index) => `${name} (maximal ${limit}${index === long.length - 1 ? " Zeichen" : ""})`);
  return { fields: long.map(([field]) => field), message: `${[parts.slice(0, -1).join(", "), parts.at(-1)].filter(Boolean).join(" und ")} prüfen.` };
}
function ordered(rows: MeterReading[]): MeterReading[] {
  return [...rows].sort((a, b) => a.reading_date.localeCompare(b.reading_date) || a.id.localeCompare(b.id));
}
function consumption(rows: MeterReading[]): string | null {
  if (rows.length < 2) return null;
  const start = rows[rows.length - 2], end = rows[rows.length - 1];
  const a = scaled(start.value), b = scaled(end.value);
  if (start.reading_date === end.reading_date || a === null || b === null || b < a
    || rows.filter(row => row.reading_date === start.reading_date || row.reading_date === end.reading_date).length !== 2) {
    return "Ablesungen prüfen: Rückgang oder mehrdeutige Ablesetage; keine automatische Verbrauchsdifferenz.";
  }
  const delta = b - a;
  return `Verbrauch: ${formatDecimal(`${delta / 10000n}.${String(delta % 10000n).padStart(4, "0")}`)} (${formatDate(start.reading_date)} bis ${formatDate(end.reading_date)})`;
}
function validDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}
function failure(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "Verbindung fehlgeschlagen. Bitte erneut versuchen.";
}

export function MeterPanel(props: MeterPanelProps) {
  return <MeterPanelContent key={`${props.propertyId}/${props.unitId ?? ""}`} {...props} />;
}

function MeterPanelContent({ propertyId, unitId, canWrite }: MeterPanelProps) {
  const [meters, setMeters] = useState<Meter[]>([]);
  const [loading, setLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [listVersion, setListVersion] = useState(0);
  const [selected, setSelected] = useState<Meter | null>(null);
  const [readings, setReadings] = useState<MeterReading[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [form, setForm] = useState<FormKind>(null);
  const [editing, setEditing] = useState<Meter | null>(null);
  const [meterForm, setMeterForm] = useState(emptyMeter);
  const [readingForm, setReadingForm] = useState(emptyReading);
  const [formError, setFormError] = useState<string | null>(null);
  const [invalid, setInvalid] = useState<MeterField[]>([]);
  const refusalId = useId();
  const { formRef, press: pressOpener } = useFormOpener<HTMLFormElement>(form !== null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const mutationLock = useRef(false);
  const alive = useRef(false);
  const selectedId = selected?.id;

  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  useEffect(() => {
    let active = true;
    listMeters(propertyId, unitId).then(rows => {
      if (active) { setMeters(rows); setListError(null); }
    }).catch(error => {
      if (active) setListError(failure(error));
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [propertyId, unitId, listVersion]);
  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    listMeterReadings(selectedId).then(rows => {
      if (active) { setReadings(ordered(rows)); setHistoryError(null); }
    }).catch(error => {
      if (active) setHistoryError(failure(error));
    }).finally(() => { if (active) setHistoryLoading(false); });
    return () => { active = false; };
  }, [selectedId, historyVersion]);

  function choose(meter: Meter) {
    if (mutationLock.current) return;
    setSelected(meter); setReadings([]); setHistoryError(null); setHistoryLoading(true);
    setHistoryVersion(value => value + 1); setForm(null); setFormError(null); setStatus(null);
  }
  function open(button: HTMLElement, kind: Exclude<FormKind, null>, meter?: Meter) {
    if (!canWrite || mutationLock.current || pressOpener(button, form === kind && editing?.id === meter?.id)) return;
    setForm(kind); setFormError(null); setInvalid([]); setStatus(null); setEditing(meter ?? null);
    setMeterForm(meter ? { number: meter.meter_number, type: meterTypeLabel(meter.meter_type), location: meter.location } : emptyMeter);
    setReadingForm(emptyReading);
  }
  function editMeter(entries: typeof emptyMeter) {
    setMeterForm(entries);
    if (!invalid.length) return;
    // A field that is put right loses its mark and its part of the message at once.
    const refusal = meterRefusal(entries);
    setInvalid(refusal?.fields ?? []);
    setFormError(refusal?.message ?? null);
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canWrite || mutationLock.current || !form) return;
    const value = canonicalValue(readingForm.value);
    if (form === "reading") {
      if (!selected || !validDate(readingForm.date) || value === null || readingForm.period.length > 50) {
        setFormError("Datum und nichtnegativen Zählerstand mit höchstens zehn Ganzzahl- und vier Nachkommastellen prüfen; Zeitraum maximal 50 Zeichen.");
        return;
      }
    } else {
      const refusal = meterRefusal(meterForm);
      setInvalid(refusal?.fields ?? []);
      if (refusal) { setFormError(refusal.message); return; }
    }
    mutationLock.current = true; setSaving(true); setFormError(null); setStatus(null);
    try {
      if (form === "reading" && selected && value !== null) {
        const row = await createMeterReading(selected.id, {
          reading_date: readingForm.date, value, period: readingForm.period.trim() || null,
        });
        if (!alive.current) return;
        setReadings(current => ordered([...current, row]));
        setStatus("Stand gespeichert.");
      } else {
        // The form shows a stored code in German; a type the user did not change keeps the stored text.
        const type = editing && meterForm.type.trim() === meterTypeLabel(editing.meter_type) ? editing.meter_type : meterForm.type.trim();
        const descriptors = { meter_number: meterForm.number.trim(), meter_type: type, location: meterForm.location.trim() };
        const row = form === "edit" && editing
          ? await updateMeter(editing.id, descriptors)
          : await createMeter({ property_id: propertyId, unit_id: unitId ?? null, ...descriptors });
        if (!alive.current) return;
        setMeters(current => current.some(item => item.id === row.id)
          ? current.map(item => item.id === row.id ? row : item) : [...current, row]);
        setSelected(current => current?.id === row.id ? row : current);
        setStatus(form === "edit" ? "Zähler gespeichert." : "Zähler angelegt.");
      }
      setForm(null);
    } catch (error) {
      if (alive.current) setFormError(failure(error));
    } finally {
      mutationLock.current = false;
      if (alive.current) setSaving(false);
    }
  }
  const difference = consumption(readings);
  const marked = (field: MeterField) => ({ "aria-invalid": formError !== null && invalid.includes(field),
    "aria-describedby": formError !== null && invalid.includes(field) ? refusalId : undefined });
  return <section aria-label="Zähler" className="card grid gap-4 [&>*]:!my-0">
    <div className={headerRow}>
      <h2>Zähler</h2>
      {canWrite && <button type="button" className="btn" disabled={loading || saving || Boolean(listError)} onClick={event => open(event.currentTarget, "create")}>Zähler anlegen</button>}
    </div>
    {status && <Notice tone="success" confirmation onClose={() => setStatus(null)}>{status}</Notice>}
    <ListState flush loading={loading} error={listError} retry={() => {
      setLoading(true); setListError(null); setListVersion(value => value + 1);
    }} empty={meters.length ? null : "Keine Zähler vorhanden."} />
    {!listError && meters.length > 0 && <DataTable wide staticRows aria-label="Zählerliste">
      <thead><tr><th>Zählernummer</th><th>Typ</th><th>Standort</th><th><span className="sr-only">Aktionen</span></th></tr></thead>
      <tbody>{meters.map(meter => <tr key={meter.id}>
        <td><BreakableText>{meter.meter_number}</BreakableText></td><td><BreakableText>{meterTypeLabel(meter.meter_type)}</BreakableText></td><td><BreakableText>{meter.location || "—"}</BreakableText></td>
        <td data-label=""><div className="actions justify-end">
          <button type="button" className="btn" disabled={saving} onClick={() => choose(meter)}>Verlauf anzeigen</button>
            {canWrite && <button type="button" className="btn" disabled={saving} onClick={event => open(event.currentTarget, "edit", meter)}>Zähler bearbeiten</button>}
        </div></td>
      </tr>)}</tbody>
    </DataTable>}
    {selected && <section className="grid gap-4 [&>*]:!my-0" aria-label={`Verlauf: ${selected.meter_number}`}>
      <h3>Verlauf: <BreakableText>{selected.meter_number}</BreakableText></h3>
      <ListState flush loading={historyLoading} error={historyError} retry={() => choose(selected)}
        empty={readings.length ? null : "Keine Ablesungen vorhanden."} />
      {!historyLoading && !historyError && <>
        {readings.length > 0 && <DataTable wide staticRows aria-label="Ablesungen">
          <thead><tr><th>Ablesedatum</th><th>Zählerstand</th><th>Zeitraum</th></tr></thead>
          <tbody>{readings.map(row => <tr key={row.id}><td>{formatDate(row.reading_date)}</td><td>{display(row.value)}</td><td><BreakableText>{row.period ?? "—"}</BreakableText></td></tr>)}</tbody>
        </DataTable>}
        {difference && <p role="status" aria-label="Verbrauch">{difference}</p>}
        {canWrite && <div className="actions"><button type="button" className="btn" disabled={saving} onClick={event => open(event.currentTarget, "reading")}>Stand erfassen</button></div>}
      </>}
    </section>}
    {form && canWrite && <form ref={formRef} onSubmit={submit} noValidate aria-label={form === "reading" ? "Stand erfassen" : "Zählerdaten"}>
      <h3>{form === "reading" ? "Stand erfassen" : form === "create" ? "Zähler anlegen" : "Zähler bearbeiten"}</h3>
      {formError && <Notice tone="error" id={refusalId} inView>{formError}</Notice>}
      <fieldset disabled={saving} style={{ border: 0, padding: 0 }}>
        {form === "reading" ? <>
          <label>Ablesedatum *<DateField required value={readingForm.date} onChange={event => setReadingForm({ ...readingForm, date: event.target.value })} /></label>
          <label>Zählerstand *<input type="text" inputMode="decimal" required value={readingForm.value} onChange={event => setReadingForm({ ...readingForm, value: event.target.value })} /></label>
          <label>Zeitraum<input type="text" maxLength={50} value={readingForm.period} onChange={event => setReadingForm({ ...readingForm, period: event.target.value })} /></label>
        </> : <>
          <label>Zählernummer *<input type="text" required maxLength={100} {...marked("number")} value={meterForm.number} onChange={event => editMeter({ ...meterForm, number: event.target.value })} /></label>
          <label>Zählertyp *<input type="text" required maxLength={50} {...marked("type")} placeholder="z. B. Kaltwasser" value={meterForm.type} onChange={event => editMeter({ ...meterForm, type: event.target.value })} /></label>
          <label>Standort<input type="text" maxLength={255} {...marked("location")} value={meterForm.location} onChange={event => editMeter({ ...meterForm, location: event.target.value })} /></label>
        </>}
        <div className="actions"><button type="submit" className="btn btn--primary">{form === "reading" ? "Stand speichern" : "Zähler speichern"}</button>
          <button type="button" className="btn" onClick={() => { if (!mutationLock.current) { setForm(null); setFormError(null); } }}>Abbrechen</button></div>
      </fieldset>
    </form>}
  </section>;
}
