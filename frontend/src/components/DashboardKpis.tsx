import { Notice } from "./ui/notice";
import { MonthSelect } from "./ui/month-select";
import { Select } from "./ui/select";
import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "../api/client";
import { centsFromDecimal, countOf, formatDate, formatMoney } from "../lib/format";
import { getDashboardKpis, type DashboardKpiResult } from "../api/dashboardKpis";
import { AccountingScopeSelector } from "./AccountingScopeSelector";
import { Card, CardContent, CardHeader, CardTitle } from "./ui/card";
import { BreakableText } from "./ui/BreakableText";

interface Props {
  properties: { id: string; name: string }[] | null;
  /** The property list could not be read; while it is still on its way the card only says that it loads. */
  propertiesFailed: boolean;
  requiresScope: boolean | null;
  sessionKey: string;
}

export function DashboardKpis(props: Props) {
  return <KpiSelection key={`${props.sessionKey}:${props.requiresScope}`} {...props} />;
}

function KpiSelection({ properties, propertiesFailed, requiresScope }: Props) {
  const now = new Date();
  const [propertyId, setPropertyId] = useState("");
  const [month, setMonth] = useState(String(now.getMonth() + 1));
  const [year, setYear] = useState(String(now.getFullYear()));
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [scopeValid, setScopeValid] = useState(true);
  const [result, setResult] = useState<DashboardKpiResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const locked = useRef(false);
  const validYear = /^\d+$/.test(year) && Number(year) >= 1 && Number(year) <= 9998;
  const validMonth = /^\d+$/.test(month) && Number(month) >= 1 && Number(month) <= 12;
  const propertyAvailable = !!properties?.some(property => property.id === propertyId);
  const ready = propertyAvailable && validYear && validMonth && requiresScope !== null
    && scopeValid && (!requiresScope || !!scopeId);

  const invalidate = useCallback(() => {
    ++generation.current;
    controller.current?.abort();
    locked.current = false;
    setResult(null); setError(null); setLoading(false);
  }, []);
  const checkScope = useCallback((valid: boolean) => {
    setScopeValid(valid);
    if (!valid) invalidate();
  }, [invalidate]);
  useEffect(() => () => { ++generation.current; controller.current?.abort(); }, []);
  useEffect(() => { if (!propertyAvailable) invalidate(); }, [propertyAvailable, invalidate]);

  async function load(selectedMonth = month) {
    if (!ready || locked.current) return;
    locked.current = true;
    const request = ++generation.current;
    const abort = new AbortController();
    controller.current?.abort(); controller.current = abort;
    setResult(null); setError(null); setLoading(true);
    try {
      const data = await getDashboardKpis({ property_id: propertyId, year: Number(year), month: Number(selectedMonth),
        ...(scopeId ? { accounting_scope_id: scopeId } : {}),
      }, abort.signal);
      if (request !== generation.current || abort.signal.aborted) return;
      if (data.payment_basis !== "assigned_rent_period" ||
        ![data.expected_rent, data.received_rent, data.arrears, data.unassigned_rent_amount].every(value => typeof value === "string" && /^(-?)(\d+)\.(\d{2})$/.test(value))) {
        throw new Error("Mietkennzahlen haben eine ungültige Zahlungsbasis oder ungültige Geldbeträge.");
      }
      setResult(data);
    } catch (reason) {
      if (request === generation.current && !abort.signal.aborted) {
        setError(errorMessage(reason, "Bitte erneut versuchen."));
      }
    } finally {
      if (request === generation.current && !abort.signal.aborted) { locked.current = false; setLoading(false); }
    }
  }

  return <Card className="grid gap-4 [&>*]:!my-0" role="region" aria-label="Mietkennzahlen">
    <CardHeader className="pb-0 [&>*]:!my-0"><CardTitle>Mietkennzahlen</CardTitle></CardHeader>
    <CardContent className="grid gap-4 [&>*]:!my-0">
      <div className="select-caption-grid form-grid [&>label]:min-w-0">
        <label>Objekt für Mietkennzahlen
          <Select value={propertyId} disabled={!properties?.length} onChange={event => {
            invalidate(); setPropertyId(event.target.value); setScopeId(null); setScopeValid(true);
          }}><option value="">Objekt auswählen</option>{properties?.map(property => <option key={property.id} value={property.id}>{property.name}</option>)}</Select>
        </label>
        <MonthSelect label="Mietmonat" value={month} onChange={event => { const next = event.target.value;
          const asked = result || loading || error; // A figure, a pending load or a failed one: the figures follow the month.
          invalidate(); setMonth(next);
          if (asked) void load(next); }} />
        <label>Mietjahr
          <input className="w-full" type="number" min="1" max="9998" step="1" value={year} aria-invalid={!validYear} onChange={event => { invalidate(); setYear(event.target.value); }} />
        </label>
        {propertyAvailable && <AccountingScopeSelector key={propertyId} propertyId={propertyId} capability="read" value={scopeId}
          onChange={id => { invalidate(); setScopeId(id); setScopeValid(true); }} onValidityChange={checkScope} />}
      </div>
      {!properties && (propertiesFailed
        ? <Notice tone="error">Objektliste nicht verfügbar. Bitte die Stammdaten erneut laden.</Notice>
        : <p role="status">Objekte werden geladen…</p>)}
      {properties?.length === 0 && <p>Keine zugänglichen Objekte für Mietkennzahlen.</p>}
      {!!properties?.length && !propertyId && <p>Bitte ein Objekt für die Mietkennzahlen auswählen.</p>}
      {!validYear && <p>Mietjahr muss eine ganze Zahl von 1 bis 9998 sein.</p>}
      {!validMonth && <p>Mietmonat muss eine ganze Zahl von 1 bis 12 sein.</p>}
      {requiresScope === null && <p>Berechtigungskontext nicht verfügbar. Bitte die Fristen erneut laden.</p>}
      {requiresScope && !scopeId && <p>Für Mietkennzahlen einen Abrechnungskreis auswählen.</p>}
      {!!scopeId && !scopeValid && <p>Abrechnungskreis für Mietkennzahlen wird geprüft oder ist ungültig. Bitte neu wählen.</p>}
      <div className="actions"><button className="btn btn--primary" disabled={!ready || loading} onClick={() => void load()}>Mietkennzahlen laden</button></div>
      {loading && <p role="status">Mietkennzahlen werden geladen…</p>}
      {error && <Notice tone="error">Mietkennzahlen nicht verfügbar: {error}</Notice>}
      {ready && result && <>
        <p><BreakableText>{result.property_name}</BreakableText> · Mietzeitraum {formatDate(result.period_start)} – {formatDate(result.period_end)}</p>
        <div className="grid gap-4 sm:grid-cols-3">
          {[["Soll-Miete", result.expected_rent], ["Ist-Miete", result.received_rent], ["Mietrückstände", result.arrears]].map(([label, amount]) =>
            <div role="group" aria-label={label} key={label} className="grid gap-2 border border-border p-4 [&>*]:!my-0"><h3>{label}</h3><p className="text-2xl font-semibold tabular-nums [overflow-wrap:anywhere]">{formatMoney(centsFromDecimal(amount))}</p></div>)}
        </div>
        <p>Kaltmiete + Nebenkosten nach dem zugeordneten Mietmonat; nicht nach Wertstellung oder Buchungsdatum.</p>
        <p>Mietrückstände: positive Netto-Salden je Mietkonto seit Mietbeginn bis zum ausgewählten Monatsende, einschließlich beendeter Mietverhältnisse; keine Verrechnung von Guthaben zwischen Mietkonten.</p>
        <p>Anzahl positive Mietkonten: {result.arrears_count}</p>
        <p>Einheiten: {result.unit_count} · Belegt: {result.occupied_units} · Leer: {result.vacant_units} · Belegungsstichtag: {formatDate(result.occupancy_date)}</p>
        <p>Leerstand: aktueller Einheitenbestand, geprüft zum ausgewählten Monatsende.</p>
        <p>{result.footnote}</p>
        {result.unassigned_rent_count > 0 && <Notice tone="error">{countOf(result.unassigned_rent_count, "Mietzahlung", "Mietzahlungen")} über {formatMoney(centsFromDecimal(result.unassigned_rent_amount))} {result.unassigned_rent_count === 1 ? "ist" : "sind"} keinem Mietmonat zugeordnet und nicht in der Ist-Miete enthalten. Bitte die Zuordnung prüfen.</Notice>}
      </>}
    </CardContent>
  </Card>;
}
