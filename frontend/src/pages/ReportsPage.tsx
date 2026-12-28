import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { ListState } from "../components/ui/list-state";
import { Select } from "../components/ui/select";
import { useEffect, useRef, useState } from "react";
import { getPropertyYearReport, getPropertyYearReportCsv, getAnlageVSummary, getAnlageVSummaryCsv, anlageVCsvUrl, listProperties } from "../api/endpoints";
import type { AnlageVSummary, Property, PropertyYearReport, PropertyYearReportQuery } from "../api/types";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { DatevExport } from "../components/DatevExport";
import { apportionabilityLabel } from "../lib/domainLabels";
import { keyTerm, keyValue } from "../lib/utils";
import { offersAnlageV } from "../lib/anlageV";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { errorMessage } from "../api/client";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../components/ui/card";
import { PAYMENT_TYPE_LABELS } from "../lib/paymentTypes";

const REPORT_PAYMENT_TYPE_LABELS: Record<string, string> = {
  ...PAYMENT_TYPE_LABELS,
  KAUTION: "Kaution (durchlaufend)",
  RUECKLAGENENTNAHME: "Rücklagenentnahme (durchlaufend)",
  NACHZAHLUNG: "Nachzahlung (Mieter)",
};

const LOAD_FAILED = "Die Übersicht konnte nicht geladen werden. Bitte erneut versuchen.";
function message(error: unknown): string {
  return error instanceof Error ? errorMessage(error, LOAD_FAILED) : LOAD_FAILED;
}

function AnlageVPanel({ query }: { query: PropertyYearReportQuery }) {
  const [summary, setSummary] = useState<AnlageVSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const lifecycle = useRef({ mounted: false, downloading: false });
  useEffect(() => {
    const state = lifecycle.current;
    state.mounted = true;
    return () => { state.mounted = false; };
  }, []);
  useEffect(() => {
    let current = true;
    setError(null);
    getAnlageVSummary(query).then(value => { if (current) setSummary(value); })
      .catch(reason => { if (current) setError(message(reason)); });
    return () => { current = false; };
  }, [query, attempt]);

  async function download() {
    const state = lifecycle.current;
    if (state.downloading || !summary) return;
    state.downloading = true;
    setDownloading(true); setDownloadError(null);
    try {
      const blob = await getAnlageVSummaryCsv(query);
      if (!state.mounted) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = `anlage-v-${query.year}.csv`;
        document.body.append(anchor); anchor.click();
      } finally { anchor.remove(); URL.revokeObjectURL(url); }
    } catch (reason) {
      if (state.mounted) setDownloadError(message(reason));
    } finally {
      state.downloading = false;
      if (state.mounted) setDownloading(false);
    }
  }
  return <section aria-label="Anlage V" className="min-w-0">
    <Card className="grid gap-4 [&>*]:!my-0">
      <CardHeader className="gap-2 pb-0 [&>*]:!my-0">
        <CardTitle>Anlage V</CardTitle>
        <CardDescription>Zuordnungshilfe, keine Steuerberatung</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 [&>*]:!my-0">
        <ListState flush loading={!summary && !error} error={error} retry={() => setAttempt(value => value + 1)} empty={null} />
        {summary && <>
          <p className="text-sm text-muted-foreground">{summary.footnote}</p>
          {summary.reconciliation.every(row => row.report_total === "0.00") && summary.unmapped.length === 0 && summary.lines.every(row => row.amount === "0.00") && <p>Keine Beträge im Zeitraum vorhanden.</p>}
          {(["Einnahmen", "Werbungskosten"] as const).map(section => <div className="grid gap-2 [&>*]:!my-0" key={section}>
            <h4 className="font-semibold">{section}</h4>
            <DataTable aria-label={`Anlage V ${section}`}>
              <thead><tr><th scope="col">Zuordnung</th><th scope="col" className="numeric">Betrag</th></tr></thead>
              <tbody>{summary.lines.filter(row => row.section === section).map(row => <tr key={row.key}>
                <th scope="row"><span className="text-sm font-normal normal-case tracking-normal text-foreground"><BreakableText>{row.label}</BreakableText></span><p className="text-sm text-muted-foreground font-normal normal-case tracking-normal whitespace-normal"><BreakableText>{row.note}</BreakableText></p></th>
                <td className="numeric">{formatMoney(centsFromDecimal(row.amount))}</td>
              </tr>)}</tbody>
            </DataTable>
          </div>)}
          <div className="grid gap-2 [&>*]:!my-0">
            <h4 className="font-semibold">Nicht zugeordnet</h4>
            {summary.unmapped.length === 0 ? <p>Keine nicht zugeordneten Beträge vorhanden.</p> : <ul className="grid gap-4 [&>*]:!my-0">
              {summary.unmapped.map((row, index) => <li key={`${row.section}-${row.code}-${index}`}>
                <span><BreakableText>{row.label}</BreakableText></span> · <span className="numeric">{formatMoney(centsFromDecimal(row.amount))}</span>
                <p className="text-sm text-muted-foreground"><BreakableText>{row.note}</BreakableText></p>
              </li>)}
            </ul>}
          </div>
          <DataTable wide aria-label="Abgleich mit der Jahresübersicht">
            <caption className="text-left font-semibold">Abgleich mit der Jahresübersicht</caption>
            <thead><tr><th scope="col">Bereich</th><th scope="col" className="numeric">Zugeordnet</th><th scope="col" className="numeric">Nicht zugeordnet</th><th scope="col" className="numeric">Jahresübersicht</th><th scope="col" className="numeric">Differenz</th></tr></thead>
            <tbody>{summary.reconciliation.map(row => <tr key={row.section}><th scope="row">{row.section}</th>
              {[row.mapped_total, row.unmapped_total, row.report_total, row.difference].map((value, index) => <td key={index} className="numeric">{formatMoney(centsFromDecimal(value))}</td>)}
            </tr>)}</tbody>
          </DataTable>
          <a href={anlageVCsvUrl(query)} className="link underline" aria-disabled={downloading} onClick={event => { event.preventDefault(); void download(); }}>Anlage V als CSV herunterladen</a>
          {downloading && <p role="status">Anlage V CSV wird geladen…</p>}
          {downloadError && <Notice tone="error">{downloadError}</Notice>}
        </>}
      </CardContent>
    </Card>
  </section>;
}

export function ReportsPage() {
  const [properties, setProperties] = useState<Property[]>([]);
  const [datevOpen, setDatevOpen] = useState(false);
  const [lookupLoading, setLookupLoading] = useState(true);
  const [lookupError, setLookupError] = useState<string | null>(null);
  const [lookupAttempt, setLookupAttempt] = useState(0);
  const [propertyId, setPropertyId] = useState("");
  const [year, setYear] = useState(() => String(new Date().getFullYear()));
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [scopeValid, setScopeValid] = useState(true);
  const [result, setResult] = useState<{ query: PropertyYearReportQuery; report: PropertyYearReport } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [querying, setQuerying] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const lifecycle = useRef({ mounted: false, generation: 0, querying: false, downloading: false });

  useEffect(() => {
    const state = lifecycle.current;
    state.mounted = true;
    return () => { state.mounted = false; state.generation++; };
  }, []);
  useEffect(() => {
    let current = true;
    listProperties().then(items => {
      if (current) setProperties(items);
    }).catch(reason => {
      if (current) setLookupError(message(reason));
    }).finally(() => { if (current) setLookupLoading(false); });
    return () => { current = false; };
  }, [lookupAttempt]);

  function invalidate() {
    lifecycle.current.generation++;
    lifecycle.current.querying = false;
    lifecycle.current.downloading = false;
    setResult(null);
    setQuerying(false);
    setDownloading(false);
    setError(null);
    setDownloadError(null);
  }
  function isCurrent(generation: number) {
    return lifecycle.current.mounted && lifecycle.current.generation === generation;
  }
  const validYear = /^\d{1,4}$/.test(year) && Number(year) >= 1 && Number(year) <= 9999;
  const validSelection = properties.some(property => property.id === propertyId) && validYear && scopeValid;

  async function showReport() {
    if (!validSelection || lifecycle.current.querying) return;
    invalidate();
    const generation = lifecycle.current.generation;
    lifecycle.current.querying = true;
    setQuerying(true);
    const query: PropertyYearReportQuery = { property_id: propertyId, year: Number(year), ...(scopeId ? { accounting_scope_id: scopeId } : {}) };
    try {
      const report = await getPropertyYearReport(query);
      if (isCurrent(generation)) setResult({ query, report });
    } catch (reason) {
      if (isCurrent(generation)) setError(message(reason));
    } finally {
      if (isCurrent(generation)) { lifecycle.current.querying = false; setQuerying(false); }
    }
  }
  async function downloadCsv() {
    if (!result || lifecycle.current.downloading) return;
    const generation = lifecycle.current.generation;
    lifecycle.current.downloading = true;
    setDownloading(true);
    setDownloadError(null);
    try {
      const blob = await getPropertyYearReportCsv(result.query);
      if (!isCurrent(generation)) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      try {
        anchor.href = url;
        anchor.download = `objekt-jahresuebersicht-${result.query.year}.csv`;
        document.body.append(anchor);
        anchor.click();
      } finally {
        anchor.remove();
        URL.revokeObjectURL(url);
      }
    } catch (reason) {
      if (isCurrent(generation)) setDownloadError(message(reason));
    } finally {
      if (isCurrent(generation)) { lifecycle.current.downloading = false; setDownloading(false); }
    }
  }

  const report = result?.report;
  const anlageVOffered = properties.some(property => property.id === result?.query.property_id && offersAnlageV(property.management_type));
  return <div className="grid gap-6 [&>*]:!my-0">
    <h1>Berichte</h1>
    <h2>Objekt-Jahresübersicht</h2>
    <ListState flush loading={lookupLoading} error={null} empty={!lookupError && !properties.length ? "Keine Objekte vorhanden. Legen Sie unter „Objekte“ ein Objekt an." : null} />
    {lookupError && <Notice tone="error">{lookupError} <button className="btn" type="button" onClick={() => {
      setLookupError(null); setLookupLoading(true); setLookupAttempt(attempt => attempt + 1);
    }}>Objekte erneut laden</button></Notice>}
    <form noValidate onSubmit={event => { event.preventDefault(); void showReport(); }} className="grid gap-4 [&>*]:!my-0">
      <div className="select-caption-stack"><label htmlFor="report-property">Objekt *</label>
        <Select id="report-property" required value={propertyId} disabled={lookupLoading} onChange={event => {
          invalidate(); setPropertyId(event.target.value); setScopeId(null); setScopeValid(true);
        }}>
          <option value="">Bitte wählen</option>
          {properties.map(property => <option key={property.id} value={property.id}>{property.name}</option>)}
        </Select>
      </div>
      <div className="grid gap-2 [&>*]:!my-0">
        <div className="select-caption-stack">
          <label htmlFor="report-year">Jahr *</label>
          <input id="report-year" type="number" min="1" max="9999" step="1" required value={year} onChange={event => { invalidate(); setYear(event.target.value); }} />
        </div>
        <p>Ganzes Kalenderjahr von 1 bis 9999.</p>
      </div>
      {propertyId && <AccountingScopeSelector key={propertyId} propertyId={propertyId} capability="read" value={scopeId} onValidityChange={setScopeValid} onChange={value => { invalidate(); setScopeId(value); }} />}
      <p>Bei gebundenen Objekten bitte den genauen Abrechnungskreis wählen. Die Übersicht erfordert vollständigen Lesezugriff auf das Objekt und das Kalenderjahr.</p>
      <div className="actions"><button className="btn btn--primary" type="submit" disabled={!validSelection || querying}>{querying ? "Übersicht wird geladen…" : "Übersicht anzeigen"}</button></div>
    </form>
    <ListState flush loading={querying} error={error} empty={null} />
    {report && <section className="grid gap-4 [&>*]:!my-0" aria-label="Jahresübersicht">
      <h2><BreakableText>{report.property_name}</BreakableText> · {report.year}</h2>
      <p>Zeitraum: {formatDate(report.period_start)} – {formatDate(report.period_end)}</p>
      <p>Einnahmen nach Wertstellungsdatum.</p>
      <p>Ausgaben nach Rechnungsdatum, bestätigte Bruttokosten.</p>
      <DataTable aria-label="Einnahmen"><thead><tr><th scope="col">Zahlungstyp</th><th scope="col" className="numeric">Betrag (EUR)</th></tr></thead><tbody>
          {report.income.map(row => <tr key={row.payment_type}><td>{REPORT_PAYMENT_TYPE_LABELS[row.payment_type] ?? "Unbekannter Zahlungstyp"}</td><td className="numeric">{formatMoney(centsFromDecimal(row.amount))}</td></tr>)}
        </tbody></DataTable>
      <ListState flush loading={false} error={null} empty={!report.income.length ? "Keine Einnahmen vorhanden." : null} />
      <DataTable wide aria-label="Ausgaben"><thead><tr><th scope="col">Kategorie</th><th scope="col">Umlagefähigkeit</th><th scope="col" className="numeric">Betrag (EUR)</th></tr></thead><tbody>
          {report.expenses.map((row, index) => <tr key={`${row.category_id}-${row.tenant_apportionability}-${index}`}><td><BreakableText>{row.category_name}</BreakableText></td><td>{apportionabilityLabel(row.tenant_apportionability)}</td><td className="numeric">{formatMoney(centsFromDecimal(row.amount))}</td></tr>)}
        </tbody></DataTable>
      <ListState flush loading={false} error={null} empty={!report.expenses.length ? "Keine Ausgaben vorhanden." : null} />
      <dl className="grid grid-cols-2 gap-2 [&>*]:!my-0"><dt className={keyTerm}>Einnahmen</dt><dd className={keyValue}>{formatMoney(centsFromDecimal(report.income_total))}</dd><dt className={keyTerm}>Ausgaben</dt><dd className={keyValue}>{formatMoney(centsFromDecimal(report.expense_total))}</dd><dt className={keyTerm}>Saldo</dt><dd className={keyValue}>{formatMoney(centsFromDecimal(report.balance))}</dd></dl>
      <p>Teilweise umlagefähige Kosten erfordern eine Prüfung; es erfolgt keine automatische Aufteilung.</p>
      <p>{report.footnote}</p>
      <button className="btn" type="button" disabled={downloading} onClick={() => void downloadCsv()}>{downloading ? "CSV wird geladen…" : "CSV herunterladen"}</button>
      {downloadError && <Notice tone="error">{downloadError}</Notice>}
      {result && anlageVOffered && <AnlageVPanel query={result.query} />}
    </section>}
    <section className="grid gap-4 [&>*]:!my-0">
      <button className="btn" type="button" aria-expanded={datevOpen} onClick={() => setDatevOpen(open => !open)}>{datevOpen ? "DATEV-Export schließen" : "DATEV-Export öffnen"}</button>
      {datevOpen && <DatevExport properties={properties} />}
    </section>
  </div>;
}
