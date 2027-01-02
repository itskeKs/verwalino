import { ListState } from "../components/ui/list-state";
import { DataTable } from "../components/ui/table";
import { BreakableText } from "../components/ui/BreakableText";
import { Notice } from "../components/ui/notice";
import { DateField } from "../components/ui/date-field";
import { Select } from "../components/ui/select";
import { formatDate, formatDateTime } from "../lib/format";
import { useEffect, useRef, useState } from "react";
import { listProperties } from "../api/endpoints";
import {
  createLetterTemplate, issueLetters, listLetterDocuments, listLetterTemplates, updateLetterTemplate,
  type LetterDocument, type LetterTemplate, type LetterTemplateInput,
} from "../api/letters";
import type { Property } from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../components/ui/dialog";

const placeholders = ["{{mieter.name}}", "{{mieter.adresse}}", "{{objekt.adresse}}", "{{objekt.name}}", "{{datum}}",
  "{{vermieter.name}}", "{{vermieter.adresse}}", "{{einheit.nummer}}", "{{einheit.lage}}", "{{einheit.flaeche}}",
  "{{vertrag.beginn}}", "{{vertrag.ende}}", "{{vertrag.kaltmiete}}", "{{vertrag.vorauszahlung}}", "{{vertrag.mietaufstellung}}", "{{vertrag.kaution}}",
  "{{vertrag.uebergabe}}", "{{vertrag.vereinbarungen}}"];
const emptyTemplate = (): LetterTemplateInput => ({ name: "", subject: "", body: "" });

// The server refuses a template with other placeholders or stray braces (`validate_template`). The same rule runs
// here before sending, so that the refusal names the text at the field it stands in.
function placeholderRefusal(value: string): string | null {
  let unknown: string | undefined;
  const rest = value.replace(/\{\{\s*([a-z.]+)\s*\}\}/g, (found: string, name: string) => {
    if (!placeholders.includes(`{{${name}}}`)) unknown ??= found;
    return "";
  });
  unknown ??= rest.match(/\{\{[^{}]*\}\}/)?.[0];
  if (unknown) return `Den Platzhalter „${unknown}“ gibt es nicht. Verwenden Sie nur die Platzhalter unter „Platzhalter und Klartext“.`;
  const stray = rest.match(/\{\{|\}\}|\{%|%\}/)?.[0];
  return stray ? `„${stray}“ ist hier nicht zulässig. Doppelte geschweifte Klammern stehen nur um die Platzhalter unter „Platzhalter und Klartext“.` : null;
}

export function LettersPage() {
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [templates, setTemplates] = useState<LetterTemplate[]>([]);
  const [properties, setProperties] = useState<Property[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [propertyId, setPropertyId] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [asOf, setAsOf] = useState("");
  const [historyReload, setHistoryReload] = useState(0);
  const [history, setHistory] = useState<{ propertyId: string; documents: LetterDocument[]; loading: boolean; error: string | null }>({ propertyId: "", documents: [], loading: false, error: null });
  const [editor, setEditor] = useState<{ id: string | null; form: LetterTemplateInput } | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [refused, setRefused] = useState<{ subject?: string | null; body?: string | null }>({});
  const [issueError, setIssueError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState<"save" | "issue" | null>(null);
  const lock = useRef<"save" | "issue" | null>(null);
  const requestId = useRef<string | null>(null);
  const alive = useRef(false);

  const editorSection = useRef<HTMLElement>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const editorOpen = editor !== null;

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    if (!editorOpen) return;
    editorSection.current?.scrollIntoView?.({ block: "nearest" });
    nameField.current?.focus();
  }, [editorOpen]);
  // The buttons are disabled while the editor is open or a save runs, so the focus goes back to the one that opened it afterwards.
  useEffect(() => {
    if (editorOpen || busy) return;
    opener.current?.focus();
    opener.current = null;
  }, [editorOpen, busy]);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    Promise.all([listProperties(), listLetterTemplates(controller.signal)])
      .then(([nextProperties, nextTemplates]) => {
        if (active) { setProperties(nextProperties); setTemplates(nextTemplates); }
      })
      .catch(error => { if (active) setLoadError(errorMessage(error)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [reload]);

  useEffect(() => {
    if (!propertyId) return;
    let active = true;
    const controller = new AbortController();
    listLetterDocuments(propertyId, controller.signal)
      .then(documents => { if (active) setHistory({ propertyId, documents, loading: false, error: null }); })
      .catch(error => { if (active) setHistory({ propertyId, documents: [], loading: false, error: errorMessage(error) }); });
    return () => { active = false; controller.abort(); };
  }, [propertyId, historyReload]);

  const template = templates.find(item => item.id === templateId);
  const property = properties.find(item => item.id === propertyId);
  const ready = canWrite && !!property && !!template && /^\d{4}-\d{2}-\d{2}$/.test(asOf) && !busy && !editor && !loading && !loadError;
  function invalidateIssue() {
    requestId.current = null; setIssueError(null); setResult(null); setConfirming(false);
  }
  function changeProperty(id: string) {
    if (lock.current) return;
    invalidateIssue(); setPropertyId(id);
    setHistory({ propertyId: id, documents: [], loading: !!id, error: null });
  }
  function openEditor(id: string | null, trigger: HTMLElement) {
    if (!canWrite || lock.current) return;
    opener.current = trigger;
    setResult(null); setConfirming(false); setSaveError(null); setRefused({});
    setEditor({ id, form: id && template ? { name: template.name, subject: template.subject, body: template.body } : emptyTemplate() });
  }
  async function saveTemplate(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite || !editor || lock.current) return;
    const next = { subject: placeholderRefusal(editor.form.subject), body: placeholderRefusal(editor.form.body) };
    setRefused(next); setSaveError(null);
    const first = next.subject ? "subject" : next.body ? "body" : null;
    if (first) { (event.currentTarget.elements.namedItem(first) as HTMLElement).focus(); return; }
    lock.current = "save"; setBusy("save"); setSaveError(null);
    try {
      const saved = editor.id ? await updateLetterTemplate(editor.id, editor.form) : await createLetterTemplate(editor.form);
      if (!alive.current) return;
      setTemplates(items => [...items.filter(item => item.id !== saved.id), saved]);
      setTemplateId(saved.id); setEditor(null); invalidateIssue();
    } catch (error) {
      if (alive.current) setSaveError(errorMessage(error));
    } finally {
      lock.current = null; if (alive.current) setBusy(null);
    }
  }
  async function issue() {
    if (!ready || !confirming || lock.current) return;
    lock.current = "issue"; setBusy("issue"); setIssueError(null); setResult(null);
    requestId.current ??= crypto.randomUUID();
    try {
      const documents = await issueLetters({ request_id: requestId.current, property_id: propertyId, template_id: templateId, as_of: asOf });
      if (!alive.current) return;
      requestId.current = null; setConfirming(false);
      setResult(documents.length ? `${documents.length === 1 ? "Ein Brief" : documents.length + " Briefe"} erstellt. Die PDFs bleiben unverändert gespeichert.` : "Keine aktuellen Mieter am gewählten Stichtag. Es wurden keine Briefe erstellt.");
      setHistory(previous => ({ propertyId, documents: [...documents, ...previous.documents.filter(item => !documents.some(next => next.id === item.id))], loading: false, error: null }));
      setHistoryReload(value => value + 1);
    } catch (error) {
      if (!alive.current) return;
      // A network/5xx failure may have happened after commit: retry with the same key.
      const uncertain = !(error instanceof ApiError) || error.status >= 500 || error.status === 408;
      if (!uncertain) requestId.current = null;
      setConfirming(false);
      setIssueError(`${errorMessage(error)}${uncertain ? " Ergebnis unklar. Bei unveränderten Eingaben wird derselbe Auftrag erneut abgefragt; bitte erneut bestätigen. Änderungen starten einen neuen Auftrag." : ""}`);
    } finally {
      lock.current = null; if (alive.current) setBusy(null);
    }
  }

  return <div className="grid gap-6 [&>*]:!my-0">
    <h1>Briefe</h1>
    {result && <Notice tone="success" confirmation onClose={() => setResult(null)}>{result}</Notice>}
    <p>Erstellen Sie für jeden Mieter am Stichtag ein PDF. Die Briefe werden nicht versendet.</p>
    <section className="card grid gap-4 [&>*]:!my-0" aria-label="Briefauswahl">
      <ListState flush loading={loading} error={loadError} retry={() => { setLoading(true); setLoadError(null); setReload(value => value + 1); }}
        empty={!templates.length ? "Keine Vorlagen vorhanden." : null} />
      {!loading && !loadError && !properties.length && <Notice tone="info">Keine Objekte vorhanden. Legen Sie unter „Objekte“ ein Objekt an.</Notice>}
      <div className="select-caption-grid form-grid">
        <label>Objekt *<Select aria-label="Objekt *" value={propertyId} disabled={!properties.length || !!busy || loading || !!loadError} onChange={event => changeProperty(event.target.value)}>
          <option value="">Objekt wählen</option>{properties.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </Select></label>
        <label>Vorlage *<Select aria-label="Vorlage *" value={editor ? "" : templateId} disabled={!templates.length || !!busy || !!editor || loading || !!loadError} onChange={event => { if (!lock.current) { invalidateIssue(); setTemplateId(event.target.value); } }}>
          <option value="">Vorlage wählen</option>{templates.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </Select></label>
        <label>Stichtag *<DateField aria-label="Stichtag *" required value={asOf} disabled={!!busy} onChange={event => { if (!lock.current) { invalidateIssue(); setAsOf(event.target.value); } }} /></label>
      </div>
      {canWrite ? <div className="actions">
        <button className="btn" disabled={!!busy || !!editor || loading || !!loadError} onClick={event => openEditor(null, event.currentTarget)}>Neue Vorlage</button>
        <button className="btn" disabled={!template || !!busy || !!editor || loading || !!loadError} onClick={event => openEditor(templateId, event.currentTarget)}>Vorlage bearbeiten</button>
        <button className="btn btn--primary" disabled={!ready} onClick={() => { if (ready && !lock.current) setConfirming(true); }}>Briefe erstellen</button>
      </div> : <p>Nur Lesezugriff. Vorlagen und bereits erstellte Briefe können eingesehen werden.</p>}
    </section>

    {issueError && <Notice tone="error" inView>{issueError}</Notice>}
    {canWrite && editor && <section ref={editorSection} className="card grid gap-4 [&>*]:!my-0">
      <h2>{editor.id ? "Gespeicherte Vorlage bearbeiten" : "Vorlage anlegen"}</h2>
      <form className="grid gap-4 [&>*]:!my-0" onSubmit={saveTemplate}>
        <fieldset disabled={!!busy} style={{ border: 0, padding: 0 }} className="form-grid">
          <label>Vorlagenname *<input ref={nameField} required value={editor.form.name} onChange={event => setEditor({ ...editor, form: { ...editor.form, name: event.target.value } })} /></label>
          <div>
            <label>Betreff *<input name="subject" required aria-invalid={!!refused.subject} aria-describedby={refused.subject ? "letter-subject-error" : undefined} value={editor.form.subject}
              onChange={event => { setRefused({ ...refused, subject: null }); setEditor({ ...editor, form: { ...editor.form, subject: event.target.value } }); }} /></label>
            {refused.subject && <p id="letter-subject-error" role="alert" className="error-text"><BreakableText>{refused.subject}</BreakableText></p>}
          </div>
          <div style={{ gridColumn: "1 / -1" }}>
            <label>Brieftext *<textarea name="body" required rows={10} aria-invalid={!!refused.body} aria-describedby={refused.body ? "letter-body-error" : undefined} value={editor.form.body}
              onChange={event => { setRefused({ ...refused, body: null }); setEditor({ ...editor, form: { ...editor.form, body: event.target.value } }); }} /></label>
            {refused.body && <p id="letter-body-error" role="alert" className="error-text"><BreakableText>{refused.body}</BreakableText></p>}
          </div>
        </fieldset>
        {saveError && <Notice tone="error">{saveError}</Notice>}
        <div className="actions">
          <button className="btn btn--primary" disabled={!!busy || !editor.form.name.trim() || !editor.form.subject.trim() || !editor.form.body.trim()} type="submit">{busy === "save" ? "Speichert…" : "Vorlage speichern"}</button>
          <button className="btn" type="button" disabled={!!busy} onClick={() => { if (!lock.current) { setEditor(null); setSaveError(null); } }}>Abbrechen</button>
        </div>
      </form>
    </section>}
    <section className="card grid gap-4 [&>*]:!my-0" aria-label="Platzhalterhilfe">
      <h2>Platzhalter und Klartext</h2>
      <p>Diese Platzhalter exakt einschließlich der doppelten geschweiften Klammern in Betreff oder Brieftext verwenden:</p>
      <ul className="flex flex-wrap gap-2 [&>*]:!my-0">{placeholders.map(value => <li className="min-w-0 rounded border p-2" key={value}>{value}</li>)}</ul>
      <p>Das Datum ist der gewählte Stichtag. Kein HTML und keine Skripte: Alle Inhalte werden ausschließlich als Klartext behandelt. Andere Platzhalter werden nicht unterstützt.</p>
      <p>Vertragsdaten beziehen sich auf den ausgewählten Mietvertrag des Empfängers. Mietbeträge gelten zum gewählten Stichtag. Bei mehreren Verträgen wird nur einer verwendet. Übergabedatum und Vereinbarungen werden über „Mietvertrag erstellen“ in der Einheit ergänzt. Bitte lassen Sie die Vorlage rechtlich prüfen.</p>
      <p>„vertrag.mietaufstellung“ enthält die Kaltmiete und Vorauszahlungen. Bei Heizkosten-Vorauszahlung über 0 erscheinen Betriebskosten-Vorauszahlung, Heizkosten-Vorauszahlung und Gesamtmiete als eigene Zeilen; auch „vertrag.vorauszahlung“ enthält dann diese Aufstellung. Bei Heizkosten-Vorauszahlung 0 bleibt „vertrag.vorauszahlung“ ein einzelner Betrag.</p>
      <p>Änderungen an einer gespeicherten Vorlage gelten nur für neue Briefe. Bereits erstellte PDFs bleiben unverändert.</p>
    </section>

    {template && !editor && <section className="card grid gap-4 [&>*]:!my-0" aria-label="Gespeicherte Vorlage">
      <h2><BreakableText>{`Gespeicherte Vorlage: ${template.name}`}</BreakableText></h2>
      <p><BreakableText>{`Betreff: ${template.subject}`}</BreakableText></p><p className="whitespace-pre-wrap"><BreakableText>{template.body}</BreakableText></p>
    </section>}
    <section className="card grid gap-4 [&>*]:!my-0" aria-label="Briefhistorie">
      <h2>Erstellte Briefe</h2>
      {!propertyId ? <p>Bitte ein Objekt wählen, um die gespeicherten Briefe zu sehen.</p> : history.propertyId === propertyId && <>
        <ListState flush loading={history.loading} error={history.error} empty={!history.documents.length ? "Keine Briefe vorhanden." : null}
          retry={busy ? undefined : () => { setHistory({ propertyId, documents: [], loading: true, error: null }); setHistoryReload(value => value + 1); }} />
        {history.documents.length > 0 && <DataTable wide><thead><tr><th>Empfänger</th><th>Betreff</th><th>Stichtag</th><th>Erstellt</th><th>Dokument</th></tr></thead><tbody>
          {history.documents.map(item => <tr key={item.id}><td><BreakableText>{item.recipient_name}</BreakableText></td><td><BreakableText>{item.subject}</BreakableText></td><td>{formatDate(item.as_of)}</td><td>{formatDateTime(item.created_at)}</td><td><a className="link underline" href={item.pdf_url} target="_blank" rel="noopener noreferrer" aria-label={`PDF für ${item.recipient_name}`}>PDF öffnen</a></td></tr>)}
        </tbody></DataTable>}
      </>}
    </section>

    <Dialog open={confirming} onOpenChange={open => { if (!lock.current) setConfirming(open); }}>
      <DialogContent onEscapeKeyDown={event => { if (lock.current) event.preventDefault(); }} onPointerDownOutside={event => { if (lock.current) event.preventDefault(); }}>
        <DialogHeader><DialogTitle>Briefe verbindlich erstellen?</DialogTitle><DialogDescription>Für alle am Stichtag aktuellen Mieter wird je Person ein unveränderliches PDF gespeichert. Es wird nichts versendet.</DialogDescription></DialogHeader>
        <p>Objekt: <BreakableText>{property?.name ?? ""}</BreakableText> · Vorlage: <BreakableText>{template?.name ?? ""}</BreakableText> · Stichtag: {formatDate(asOf)}</p>
        <DialogFooter><button className="btn btn--primary" disabled={!ready} onClick={() => void issue()}>{busy === "issue" ? "Erstellt…" : "Jetzt erstellen"}</button><button className="btn" disabled={!!busy} onClick={() => { if (!lock.current) setConfirming(false); }}>Abbrechen</button></DialogFooter>
      </DialogContent>
    </Dialog>
  </div>;
}
