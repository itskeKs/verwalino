import { Notice } from "./ui/notice";
import { ListState } from "./ui/list-state";
import { useConfirm } from "./ui/useConfirm";
import { DataTable } from "./ui/table";
import { Select } from "./ui/select";
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { formatDateTime } from "../lib/format";
import { ApiError } from "../api/client";
import { getMailDispatch, sendMailDispatch } from "../api/mail";
import type { MailAttempt, MailBlocker, MailDispatchHistory, MailKind } from "../api/mail";
import { useAuth } from "../auth/useAuth";

interface Props { kind: MailKind; documentId: string }
interface PendingRequest { personId: string; requestId: string }
const labels: Record<MailAttempt["status"], string> = {
  accepted: "SMTP angenommen (kein Zustellnachweis)",
  failed: "Fehlgeschlagen",
  unknown: "Ausgang unklar – vor erneutem Versand prüfen",
  prepared: "Ausgang unklar – vor erneutem Versand prüfen (vorbereitet)",
};
function errorMessage(error: unknown): string {
  return error instanceof ApiError ? `HTTP ${error.status}: ${error.message}` : String(error);
}
/** The text of the server stands in front of a sentence of our own and ends with a full stop, unless it has its own mark. */
function sentence(text: string): string {
  const trimmed = text.trim();
  return /[.!?…]$/u.test(trimmed) ? trimmed : `${trimmed}.`;
}
function BlockerNote({ blocker }: { blocker: MailBlocker }) {
  if (blocker.code === "no_owner_at_meeting_date") {
    return <Notice tone="warning">Zum Versammlungstermin ist noch kein Eigentümer eingetragen. Eigentümer werden bei den <Link to={`/objekte/${blocker.property_id}`} className="link">Einheiten</Link> eingetragen.</Notice>;
  }
  return <Notice tone="warning"><div className="grid gap-2 [&>*]:!my-0">
    <p>Für die Einladung fehlt die Postanschrift von:</p>
    <ul className="grid list-none gap-2 p-0 [&>*]:!my-0">{blocker.owners.map(owner => <li key={owner.person_id}>
      <Link to={`/personen/${owner.person_id}`} className="link underline">{owner.name || "Person ohne Namen"}</Link>
    </li>)}</ul></div></Notice>;
}
function unresolved(attempt: MailAttempt) {
  return attempt.status === "prepared" || attempt.status === "unknown" || !attempt.completed_at;
}

export function MailDispatch(props: Props) {
  const { session, loading } = useAuth();
  if (loading) return <ListState loading error={null} empty={null} />;
  if (!session) return null;
  const canSend = session.role === "OWNER_ADMIN" || session.role === "CLERK";
  // A new document/session must never inherit a selection or an idempotency key.
  return <MailDispatchPanel key={`${session.organization_id}:${session.user_id}:${props.kind}:${props.documentId}`} {...props} canSend={canSend} />;
}

function MailDispatchPanel({ kind, documentId, canSend }: Props & { canSend: boolean }) {
  const confirm = useConfirm();
  const selectId = useId();
  const [data, setData] = useState<MailDispatchHistory | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [sendError, setSendError] = useState<string | null>(null);
  const [personId, setPersonId] = useState("");
  const [pending, setPending] = useState<PendingRequest | null>(null);
  const [sending, setSending] = useState(false);
  const busy = useRef(false);
  const mounted = useRef(false);
  const generation = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const acknowledged = useRef<MailAttempt[]>([]);

  const reload = useCallback(async () => {
    const current = ++generation.current;
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    setLoading(true);
    setLoadError(null);
    try {
      const history = await getMailDispatch(kind, documentId, abort.signal);
      if (!mounted.current || current !== generation.current) return;
      // Retain POST acknowledgements if a refreshed history has not caught up yet.
      const ids = new Set(history.attempts.map(attempt => attempt.id));
      setData({ ...history, attempts: [...history.attempts, ...acknowledged.current.filter(attempt => !ids.has(attempt.id))] });
    } catch (error) {
      if (!mounted.current || current !== generation.current) return;
      setLoadError(errorMessage(error));
    } finally {
      if (mounted.current && current === generation.current) setLoading(false);
    }
  }, [kind, documentId]);

  useEffect(() => {
    mounted.current = true;
    void reload();
    return () => { mounted.current = false; controller.current?.abort(); };
  }, [reload]);

  const recipient = data?.recipients.find(item => item.person_id === personId);
  const blocked = data?.attempts.some(attempt => attempt.person_id === personId && unresolved(attempt));
  const disabled = loading || !!loadError || sending || !recipient?.email?.trim() || blocked;

  async function send() {
    if (busy.current || disabled || !canSend || !recipient) return;
    busy.current = true;
    try {
      const accepted = await confirm({
        title: "E-Mail versenden?",
        description: `Die E-Mail für ${recipient.name} geht an ${recipient.email} und der Versuch wird lokal protokolliert. Die SMTP-Annahme ist kein Zustellnachweis. Bitte prüfen Sie Zugang und Fristen gesondert.`,
        action: "E-Mail versenden",
      });
      if (!accepted || !mounted.current) return;
      const request = pending ?? { personId: recipient.person_id, requestId: crypto.randomUUID() };
      setPending(request);
      setSending(true);
      setSendError(null);
      try {
        const attempt = await sendMailDispatch(kind, documentId, request.personId, request.requestId);
        if (!mounted.current) return;
        acknowledged.current = [...acknowledged.current.filter(item => item.id !== attempt.id), attempt];
        setData(previous => previous && ({ ...previous, attempts: [...previous.attempts.filter(item => item.id !== attempt.id), attempt] }));
        setPending(null);
      } catch (error) {
        if (!mounted.current) return;
        // Keep the exact request for an explicit retry, never start a new attempt on a transport error.
        setSendError(errorMessage(error));
      }
      if (mounted.current) await reload();
    } catch (error) {
      if (mounted.current) setSendError(errorMessage(error));
    } finally {
      busy.current = false;
      if (mounted.current) setSending(false);
    }
  }

  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="E-Mail-Versand">
    <h2>E-Mail-Versand</h2>
    <p>Versandversuche werden lokal protokolliert. SMTP-Annahme ist kein Zustellnachweis. Zugang und Fristen sind gesondert zu prüfen.</p>
    {data && (loading || loadError) && <p>Die angezeigte Versandhistorie ist möglicherweise veraltet. Versand ist bis zur Aktualisierung gesperrt.</p>}
    {data?.blocker && <BlockerNote blocker={data.blocker} />}
    {sendError && <Notice tone="error">Versandversuch: {sentence(sendError)} Vor einem erneuten Versuch die Historie prüfen.</Notice>}
    {!loadError && <div className="actions"><button type="button" className="btn" disabled={loading || sending} onClick={() => void reload()}>Versandhistorie neu laden</button></div>}
    {data && canSend && !data.blocker && <div className="grid gap-4 [&>*]:!my-0">
      <div className="select-caption-stack">
        <label htmlFor={selectId}>E-Mail-Empfänger</label>
        <Select id={selectId} value={personId} disabled={loading || !!loadError || sending || !!pending} onChange={event => setPersonId(event.target.value)}>
          <option value="">Bitte Person auswählen</option>
          {data.recipients.map(item => <option key={item.person_id} value={item.person_id}>{item.name}</option>)}
        </Select>
      </div>
      {recipient && <p className="w-full">E-Mail: {recipient.email || "Keine E-Mail-Adresse hinterlegt – Versand nicht möglich."}</p>}
      {!data.recipients.length && <p className="w-full">Keine Empfänger für dieses Dokument vorhanden.</p>}
      {blocked && <p className="w-full">Ausgang unklar – vor erneutem Versand prüfen</p>}
      <div className="actions">
        <button type="button" className="btn btn--primary" disabled={!!disabled} onClick={() => void send()}>
          {sending ? "Versand läuft…" : pending ? "Denselben Versandversuch wiederholen" : "E-Mail-Versand bestätigen"}
        </button>
      </div>
    </div>}
    <h3>Versandhistorie</h3>
    <ListState flush loading={loading} error={loadError && `Versandhistorie konnte nicht geladen werden: ${loadError}`}
      retry={() => void reload()} empty={data && !data.attempts.length ? "Keine Versandversuche vorhanden." : null} />
    {!!data?.attempts.length && <DataTable wide>
      <thead><tr><th>Person</th><th>E-Mail</th><th>Status</th><th>Vorbereitet am</th><th>Abgeschlossen am</th><th>Versand-PDF</th></tr></thead>
      <tbody>{[...data.attempts].sort((a, b) => b.created_at.localeCompare(a.created_at)).map(attempt => <tr key={attempt.id}>
        <td data-label="Person"><span className="cell-name">{data.recipients.find(item => item.person_id === attempt.person_id)?.name ?? "—"}</span></td>
        <td data-label="E-Mail"><span className="cell-name">{attempt.email}</span></td><td data-label="Status">{labels[attempt.status]}</td><td data-label="Vorbereitet am">{formatDateTime(attempt.created_at)}</td><td data-label="Abgeschlossen am">{attempt.completed_at ? formatDateTime(attempt.completed_at) : "—"}</td>
        <td data-label="Versand-PDF"><a className="link" href={`/api/mail/${kind}/${encodeURIComponent(documentId)}/${encodeURIComponent(attempt.id)}/pdf`} target="_blank" rel="noopener">Versand-PDF öffnen</a></td>
      </tr>)}</tbody>
    </DataTable>}
  </section>;
}
