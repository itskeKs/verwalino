import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./ui/dialog";
import { ListState } from "./ui/list-state";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "./ui/BreakableText";
import { DateField } from "./ui/date-field";
import { Select } from "./ui/select";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { createDunningBatch, previewDunningBatch, sumBatchAmounts } from "../api/dunningBatch";
import type { DunningBatchCreate, DunningBatchInput, DunningBatchPreview } from "../api/dunningBatch";
import type { DunningNotice } from "../api/types";
import { useAuth } from "../auth/useAuth";
import { AccountingScopeSelector } from "./AccountingScopeSelector";
import { centsFromDecimal, countOf, formatDate, formatMoney } from "../lib/format";
import { managementLabel } from "../lib/domainLabels";
import { amountMessage, parseGermanAmount } from "../lib/germanAmount";

/** A reminder run is for rent: the selector and the sentence that asks for a scope name the same type. */
const SCOPE_KIND = "MIET";

interface Props {
  periodStart: string;
  periodEnd: string;
  properties: { id: string; name: string }[];
}

function validDate(value: string): boolean {
  const date = new Date(`${value}T00:00:00Z`);
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
}

export function DunningBatch({ periodStart, periodEnd, properties }: Props) {
  const { session, loading } = useAuth();
  const canWrite = !loading && (session?.role === "OWNER_ADMIN" || session?.role === "CLERK");
  const sessionKey = `${session?.organization_id}:${session?.user_id}:${session?.role}`;
  const [open, setOpen] = useState(false);
  const [policy, setPolicy] = useState<{ session: string; requiresScope: boolean } | null>(null);
  const [policyError, setPolicyError] = useState<string | null>(null);
  const [policyRevision, setPolicyRevision] = useState(0);
  const [referenceDate, setReferenceDate] = useState("");
  const [threshold, setThreshold] = useState("");
  const [grace, setGrace] = useState("0");
  const [propertyId, setPropertyId] = useState("");
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [scopeValid, setScopeValid] = useState(true);
  const [preview, setPreview] = useState<{ key: string; input: DunningBatchInput; data: DunningBatchPreview } | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<{ session: string; body: DunningBatchCreate } | null>(null);
  const [created, setCreated] = useState<{ session: string; notices: DunningNotice[] } | null>(null);
  const busyRef = useRef(false);
  const generation = useRef(0);
  const live = useRef(true);
  const contextKey = JSON.stringify([sessionKey, periodStart, periodEnd, referenceDate, threshold, grace, propertyId, scopeId, scopeValid]);
  const activeContext = useRef(contextKey);
  const activeSession = useRef(sessionKey);
  useEffect(() => {
    activeContext.current = contextKey;
    activeSession.current = sessionKey;
    generation.current += 1;
    setPreview(null); setSelected([]); setConfirming(false); setError(null);
  }, [contextKey, sessionKey]);
  useEffect(() => {
    live.current = true;
    return () => { live.current = false; generation.current += 1; };
  }, []);

  useEffect(() => {
    if (!open || !canWrite) return;
    let current = true;
    setPolicy(null); setPolicyError(null);
    api.get<{ requires_accounting_scope: boolean }>("/api/fristen/context").then(result => {
      if (!current) return;
      if (typeof result.requires_accounting_scope !== "boolean") throw new Error("Berechtigungskontext ungültig.");
      setPolicy({ session: sessionKey, requiresScope: result.requires_accounting_scope });
    }).catch(reason => { if (current) setPolicyError(reason instanceof Error ? reason.message : String(reason)); });
    return () => { current = false; };
  }, [open, canWrite, sessionKey, policyRevision]);

  function invalidate() {
    generation.current += 1;
    setPreview(null);
    setSelected([]);
    setConfirming(false);
    setError(null);
  }

  const parsedThreshold = parseGermanAmount(threshold);
  const normalizedThreshold = parsedThreshold !== null && !parsedThreshold.startsWith("-") ? parsedThreshold : null;
  const thresholdRefused = threshold.trim() !== "" && normalizedThreshold === null;
  const inputValid = validDate(periodStart) && validDate(periodEnd) && periodStart <= periodEnd
    && validDate(referenceDate) && normalizedThreshold !== null
    && /^\d+$/.test(grace) && Number.isSafeInteger(Number(grace))
    && policy?.session === sessionKey && (!policy.requiresScope || !!scopeId)
    && scopeValid && (!propertyId || !!scopeId);
  const currentPreview = preview?.key === contextKey ? preview : null;
  const chosen = currentPreview?.data.candidates.filter(row => selected.includes(row.lease_agreement_id)) ?? [];
  const principal = sumBatchAmounts(chosen.map(row => row.principal_amount));
  const total = sumBatchAmounts(chosen.map(row => row.total_amount));

  async function loadPreview() {
    if (!canWrite || !inputValid || busyRef.current || pending) return;
    const input: DunningBatchInput = {
      period_start: periodStart, period_end: periodEnd, reference_date: referenceDate,
      threshold: normalizedThreshold!, grace_days: Number(grace),
      ...(scopeId ? { accounting_scope_id: scopeId } : {}),
    };
    invalidate(); setCreated(null);
    const revision = generation.current;
    const submittedContext = contextKey;
    busyRef.current = true; setBusy(true);
    try {
      const data = await previewDunningBatch(input);
      if (!live.current || generation.current !== revision || activeContext.current !== submittedContext) return;
      if (!Array.isArray(data.candidates) || typeof data.source_digest !== "string" || !data.source_digest) throw new Error("Unvollständige Mahnlaufvorschau. Bitte erneut prüfen.");
      // Fail closed on malformed monetary rows rather than confirming guessed totals.
      for (const row of data.candidates) sumBatchAmounts([row.principal_amount, row.fee_amount, row.interest_amount, row.total_amount]);
      if (new Set(data.candidates.map(row => row.lease_agreement_id)).size !== data.candidates.length) throw new Error("Doppelte Mietverträge in der Vorschau. Bitte erneut prüfen.");
      setPreview({ key: submittedContext, input, data });
    } catch (err) {
      if (live.current && generation.current === revision && activeContext.current === submittedContext) setError(err instanceof ApiError ? `HTTP ${err.status}: ${err.message}` : err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (live.current) setBusy(false);
    }
  }

  async function createDrafts(retry = false) {
    if (!canWrite || busyRef.current || (pending && pending.session !== sessionKey)) return;
    if (!retry && (!inputValid || !currentPreview || chosen.length === 0 || pending)) return;
    const body = retry ? pending?.body : {
      ...currentPreview!.input, lease_agreement_ids: [...new Set(chosen.map(row => row.lease_agreement_id))],
      expected_source_digest: currentPreview!.data.source_digest, request_id: crypto.randomUUID(),
    };
    if (!body) return;
    const submittedSession = sessionKey;
    // Persist before dispatch: a lost response must never mint a second request key.
    setPending({ session: submittedSession, body });
    busyRef.current = true; setBusy(true); setError(null); setConfirming(false);
    try {
      const notices = await createDunningBatch(body);
      if (!live.current || activeSession.current !== submittedSession) return;
      if (!Array.isArray(notices) || !notices.length || notices.some(notice => !notice.id || notice.status !== "draft")) throw new Error("Unerwartete Anlageantwort; Entwurfsstatus nicht bestätigt.");
      setCreated({ session: submittedSession, notices }); setPending(null); setPreview(null); setSelected([]);
    } catch (err) {
      if (!live.current || activeSession.current !== submittedSession) return;
      const definitive = err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 408;
      if (definitive) { setPending(null); setPreview(null); setSelected([]); }
      setError(`${err instanceof ApiError ? `HTTP ${err.status}: ${err.message}` : err instanceof Error ? err.message : String(err)}${definitive ? " Bitte Eingaben/Berechtigungen prüfen und die Vorschau erneut laden." : " Ergebnis ungewiss. Nur den identischen Auftrag erneut versuchen; keine neuen Entwürfe starten."}`);
    } finally {
      busyRef.current = false;
      if (live.current) setBusy(false);
    }
  }

  if (!canWrite) return null;
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Mahnlauf">
    <button type="button" className="btn" aria-expanded={open} onClick={() => { setOpen(!open); if (!pending) invalidate(); }}>
      {open ? "Mahnlauf schließen" : "Mahnlauf öffnen"}
    </button>
    {open && <div className="grid gap-4 [&>*]:!my-0">
      <h2>Mahnlauf vorbereiten</h2>
      <p>Zeitraum: {formatDate(periodStart)} bis {formatDate(periodEnd)}. Der Stichtag ist ausdrücklich anzugeben.</p>
      <p>Es entstehen nur Mahnentwürfe. Originale bleiben unverändert; Entwürfe werden nicht ausgestellt, versendet oder als PDF erzeugt.</p>
      <p>Gebühren und Verzugszinsen richten sich nach den Mahneinstellungen der Organisation.</p>
      {policyError && <ListState loading={false} error={policyError} retry={() => setPolicyRevision(value => value + 1)} empty={null} />}
      {!policy && !policyError && <p>Berechtigungskontext wird geprüft…</p>}
      {policy?.session === sessionKey && policy.requiresScope && !scopeId && <p>Für diesen Mahnlauf einen {managementLabel(SCOPE_KIND)}-Abrechnungskreis mit Vorbereitungsrecht auswählen.</p>}
      <fieldset disabled={!!pending} className="select-caption-grid form-grid min-w-0 border-0 p-0 [&>*]:!my-0">
        <label>Stichtag *<DateField value={referenceDate} onChange={e => { invalidate(); setReferenceDate(e.target.value); }} /></label>
        <label>Mindestrückstand (EUR) *<input inputMode="decimal" value={threshold} aria-invalid={thresholdRefused ? true : undefined} aria-describedby={thresholdRefused ? "dunning-threshold-error" : undefined}
          onChange={e => { invalidate(); setThreshold(e.target.value); }} /></label>
        <label>Karenztage<input inputMode="numeric" value={grace} onChange={e => { invalidate(); setGrace(e.target.value); }} /></label>
        <label className="min-w-0">Immobilie für Abrechnungskreis<Select className="w-full" value={propertyId} onChange={e => { invalidate(); setPropertyId(e.target.value); setScopeId(null); setScopeValid(!e.target.value); }}><option value="">Ohne expliziten Abrechnungskreis</option>{properties.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></label>
        {propertyId && <div className="form-full-width"><AccountingScopeSelector key={propertyId} propertyId={propertyId} kind={SCOPE_KIND} capability="prepare" explainNone value={scopeId}
          onChange={id => { invalidate(); setScopeId(id); }} onValidityChange={setScopeValid} /></div>}
      </fieldset>
      {thresholdRefused && <p id="dunning-threshold-error" role="alert" className="error-text">{amountMessage("Mindestrückstand (EUR)", true)}</p>}
      <button type="button" className="btn btn--primary" disabled={!inputValid || busy || !!pending} onClick={() => void loadPreview()}>Mahnlauf prüfen</button>
      {error && <Notice tone="error">{error}</Notice>}
      {pending && <div className="grid gap-4 [&>*]:!my-0">
        <p>Gespeicherter Auftrag: {pending.body.lease_agreement_ids.length} Mahnentwürfe; Zeitraum {formatDate(pending.body.period_start)} bis {formatDate(pending.body.period_end)}, Stichtag {formatDate(pending.body.reference_date)}. Eingaben bleiben bis zur Klärung gesperrt.</p>
        <button type="button" className="btn" disabled={busy || pending.session !== sessionKey} onClick={() => void createDrafts(true)}>Identischen Auftrag erneut versuchen</button>
        {pending.session !== sessionKey && <p role="alert">Der ungewisse Auftrag gehört zu einer anderen Sitzung. Bitte zuerst mit der ursprünglichen Sitzung klären.</p>}
      </div>}
      {currentPreview && !pending && <div className="grid gap-4 [&>*]:!my-0">
        <p>{countOf(currentPreview.data.candidates.length, "geeigneter Rückstand", "geeignete Rückstände")} oberhalb des Mindestbetrags.</p>
        <div className="actions [&>*]:!my-0">
          <button type="button" className="btn" onClick={() => setSelected(currentPreview.data.candidates.map(row => row.lease_agreement_id))}>Alle geeigneten Rückstände auswählen</button>
          <button type="button" className="btn" onClick={() => setSelected([])}>Auswahl aufheben</button>
        </div>
        <DataTable wide="xl"><thead><tr><th><span className="sr-only">Auswahl</span></th><th>Mieter</th><th>Objekt / Einheit</th><th className="numeric">Hauptforderung</th><th className="numeric">Gebühr</th><th className="numeric">Zinsen</th><th className="numeric">Gesamt</th><th>Stufe</th></tr></thead><tbody>
          {currentPreview.data.candidates.map(row => <tr key={row.lease_agreement_id}>
            <td data-label=""><label className="choice-cell"><input type="checkbox" aria-label={`${row.person_name} · ${row.property_name} / Einheit ${row.unit_number} auswählen`} checked={selected.includes(row.lease_agreement_id)} onChange={e => { setConfirming(false); setSelected(e.target.checked ? [...selected, row.lease_agreement_id] : selected.filter(id => id !== row.lease_agreement_id)); }} /></label></td>
            <td><BreakableText>{row.person_name}</BreakableText></td>
            <td><BreakableText>{`${row.property_name} / ${row.unit_number}`}</BreakableText></td><td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(row.principal_amount))}</span></td><td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(row.fee_amount))}</span></td><td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(row.interest_amount))}</span></td><td className="numeric"><span className="amount">{formatMoney(centsFromDecimal(row.total_amount))}</span></td><td>{row.level}</td>
          </tr>)}
        </tbody></DataTable>
        <div className="actions [&>*]:!my-0">
          <button type="button" className="btn btn--primary" disabled={!chosen.length || busy} onClick={() => setConfirming(true)}>Auswahl bestätigen</button>
        </div>
        {confirming && chosen.length > 0 && <Dialog open onOpenChange={setConfirming}>
          <DialogContent>
          <DialogTitle>Mahnentwürfe anlegen</DialogTitle>
          <DialogDescription>{chosen.length} Mahnentwürfe: Hauptforderung {formatMoney(centsFromDecimal(principal))}; Gesamtsumme {formatMoney(centsFromDecimal(total))}.</DialogDescription>
          <p>Nur Entwürfe, keine Ausstellung und kein Versand.</p>
          <DialogFooter>
            <button type="button" className="btn btn--primary" disabled={busy} onClick={() => void createDrafts()}>Mahnentwürfe anlegen</button>
            <button type="button" className="btn" onClick={() => setConfirming(false)}>Abbrechen</button>
          </DialogFooter>
          </DialogContent>
        </Dialog>}
      </div>}
      {created?.session === sessionKey && <Notice tone="success" sticky onClose={() => setCreated(null)}><p>{created.notices.length} Mahnentwürfe angelegt.</p>{created.notices.map((notice, index) => <p key={notice.id}><Link className="underline" to={`/mahnungen/${encodeURIComponent(notice.id)}`}>Entwurf {index + 1} öffnen</Link></p>)}</Notice>}
    </div>}
  </section>;
}
