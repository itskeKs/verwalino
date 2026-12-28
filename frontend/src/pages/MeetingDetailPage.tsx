import { useConfirm } from "../components/ui/useConfirm";
import { DataTable } from "../components/ui/table";
import { Notice } from "../components/ui/notice";
import { ListState } from "../components/ui/list-state";
import { headerRow } from "../lib/utils";
import { Select } from "../components/ui/select";
/**
 * Meeting detail page -- Versammlungs-Detailansicht with:
 * - Overview (date, type, location, status)
 * - Invitation/protocol text editing
 * - Agenda items (TOPs): create, list, edit, delete
 * - Resolutions (Beschlüsse): create per TOP, vote tallies, result
 * - "Als gehalten markieren" action (after which only protocol is editable)
 * - Niederschrift-PDF download
 * - "In Beschluss-Sammlung übernehmen" per resolution
 *
 * M8 Versammlung: full meeting lifecycle with 409 handling for held meetings.
 */

import { ListBackLink } from "../components/ListBackLink";
import { useEffect, useState, useCallback, useRef } from "react";
import { useParams } from "react-router-dom";
import {
  getMeeting,
  updateMeeting,
  markMeetingHeld,
  deleteMeeting,
  listAgendaItems,
  createAgendaItem,
  updateAgendaItem,
  deleteAgendaItem,
  listResolutions,
  createResolution,
  deleteResolution,
  enterIntoRegister,
  meetingProtocolPdfUrl,
  meetingInvitationPdfUrl,
  listProperties,
} from "../api/endpoints";
import type {
  Meeting,
  AgendaItem,
  Resolution,
  ResolutionCreate,
  Property,
} from "../api/types";
import { ApiError, errorMessage } from "../api/client";
import { BreakableText } from "../components/ui/BreakableText";
import { parseGermanQuantity, quantityMessage } from "../lib/germanAmount";
import { MailDispatch } from "../components/MailDispatch";
import { formatDate } from "../lib/format";
import { formatMeaNumber } from "../lib/mea";

const STATUS_LABELS: Record<string, string> = {
  PLANNED: "Geplant",
  HELD: "Durchgeführt",
};

const STATUS_CSS: Record<string, string> = {
  PLANNED: "badge--draft",
  HELD: "badge--confirmed",
};

const MEETING_TYPE_LABELS: Record<string, string> = {
  ORDENTLICH: "Ordentlich",
  AUSSERORDENTLICH: "Außerordentlich",
};

const RESULT_LABELS: Record<string, string> = {
  ANGENOMMEN: "Angenommen",
  ABGELEHNT: "Abgelehnt",
};

const MEA_FIELDS = [
  { field: "votes_yes_mea", label: "MEA Ja" },
  { field: "votes_no_mea", label: "MEA Nein" },
  { field: "votes_abstain_mea", label: "MEA Enthaltung" },
] as const;

const RESULT_CSS: Record<string, string> = {
  ANGENOMMEN: "badge--confirmed",
  ABGELEHNT: "badge--rejected",
};

/** The confirmation of "Versammlung löschen": a planned meeting goes with its TOPs and Beschlüsse, so it names them. */
function deleteMeetingConfirmation(topCount: number, resolutionCount: number): string {
  const base = "Nur geplante Versammlungen können gelöscht werden.";
  const parts = [
    topCount > 0 ? (topCount === 1 ? "1 TOP" : `${topCount} TOPs`) : null,
    resolutionCount > 0 ? (resolutionCount === 1 ? "1 Beschluss" : `${resolutionCount} Beschlüsse`) : null,
  ].filter((part): part is string => part !== null);
  if (parts.length === 0) return base;
  const single = parts.length === 1 && (topCount === 1 || resolutionCount === 1);
  return `${base} ${parts.join(" und ")} dieser Versammlung ${single ? "wird" : "werden"} mit gelöscht.`;
}

function emptyResolutionForm(meetingId: string): ResolutionCreate {
  return {
    meeting_id: meetingId,
    wording: "",
    votes_yes: 0,
    votes_no: 0,
    votes_abstain: 0,
    result: "ANGENOMMEN",
    agenda_item_id: null,
    votes_yes_mea: null,
    votes_no_mea: null,
    votes_abstain_mea: null,
    majority_type: null,
  };
}

export function MeetingDetailPage() {
  const confirm = useConfirm();
  const { meetingId } = useParams<{ meetingId: string }>();

  const [meeting, setMeeting] = useState<Meeting | null>(null);
  const [properties, setProperties] = useState<Property[]>([]);
  const [agendaItems, setAgendaItems] = useState<AgendaItem[]>([]);
  const [resolutions, setResolutions] = useState<Resolution[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionLoading, setActionLoading] = useState(false);

  // Editing states
  const [editingProtocol, setEditingProtocol] = useState(false);
  const [protocolDraft, setProtocolDraft] = useState("");
  const [editingInvitation, setEditingInvitation] = useState(false);
  const [invitationDraft, setInvitationDraft] = useState("");

  // TOP creation
  const [showTopForm, setShowTopForm] = useState(false);
  const [topTitle, setTopTitle] = useState("");
  const [topDescription, setTopDescription] = useState("");
  const [topSaving, setTopSaving] = useState(false);

  // TOP editing
  const [editingTopId, setEditingTopId] = useState<string | null>(null);
  const [editTopTitle, setEditTopTitle] = useState("");
  const [editTopDescription, setEditTopDescription] = useState("");

  // Resolution creation
  const [showResolutionForm, setShowResolutionForm] = useState(false);
  const [resForm, setResForm] = useState<ResolutionCreate>(
    emptyResolutionForm(""),
  );
  const [resSaving, setResSaving] = useState(false);
  const [showMeaFields, setShowMeaFields] = useState(false);
  // The form holds the MEA votes as typed; the first one that is no number is named here and nothing is sent.
  const [meaRefusal, setMeaRefusal] = useState<{ field: (typeof MEA_FIELDS)[number]["field"]; message: string } | null>(null);
  const resolutionForm = useRef<HTMLFormElement>(null);
  // The refused field takes the focus, also when the fields were hidden and the refusal shows them.
  useEffect(() => {
    if (meaRefusal) resolutionForm.current?.querySelector<HTMLInputElement>('input[aria-invalid="true"]')?.focus();
  }, [meaRefusal]);

  // Register transfer tracking (to disable button after success)
  const [registeredResolutions, setRegisteredResolutions] = useState<
    Set<string>
  >(new Set());

  const reload = useCallback(() => {
    if (!meetingId) return;
    setLoading(true);
    setError(null);
    Promise.all([
      getMeeting(meetingId),
      listAgendaItems(meetingId),
      listResolutions(meetingId),
      listProperties(),
    ])
      .then(([m, a, r, p]) => {
        setMeeting(m);
        setAgendaItems(a);
        setResolutions(r);
        setProperties(p);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          setError("Nicht authentifiziert.");
        } else {
          setError(errorMessage(err));
        }
      })
      .finally(() => setLoading(false));
  }, [meetingId]);

  useEffect(() => {
    reload();
  }, [reload]);

  const isPlanned = meeting?.status === "PLANNED";
  const isHeld = meeting?.status === "HELD";

  function getPropertyName(propertyId: string): string {
    const prop = properties.find((p) => p.id === propertyId);
    return prop ? prop.name : "—";
  }

  // --- Meeting update helpers ---

  async function saveProtocol() {
    if (!meetingId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await updateMeeting(meetingId, {
        protocol_text: protocolDraft,
      });
      setMeeting(updated);
      setEditingProtocol(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: Änderung nicht möglich. Nur das Protokoll kann nach Durchführung bearbeitet werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  async function saveInvitation() {
    if (!meetingId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await updateMeeting(meetingId, {
        invitation_text: invitationDraft,
      });
      setMeeting(updated);
      setEditingInvitation(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: Nach Durchführung der Versammlung kann der Einladungstext nicht mehr geändert werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  async function handleMarkHeld() {
    if (!meetingId) return;
    const confirmed = await confirm({
      title: "Versammlung als durchgeführt markieren?",
      description: "Danach kann nur noch das Protokoll bearbeitet werden. TOPs und Beschlüsse können nicht mehr geändert werden.",
      action: "Als durchgeführt markieren",
      destructive: true,
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await markMeetingHeld(meetingId);
      setMeeting(updated);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError("Fehler: Die Versammlung wurde bereits als durchgeführt markiert.");
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDelete() {
    if (!meetingId) return;
    const confirmed = await confirm({
      title: "Versammlung löschen?",
      description: deleteMeetingConfirmation(agendaItems.length, resolutions.length),
      action: "Löschen bestätigen",
      destructive: true,
    });
    if (!confirmed) return;
    setActionLoading(true);
    setActionError(null);
    try {
      await deleteMeeting(meetingId);
      window.location.href = "/versammlungen";
    } catch (err) {
      // The API says in German why the meeting stays (held, or a Beschluss is in the Beschluss-Sammlung).
      setActionError(errorMessage(err));
    } finally {
      setActionLoading(false);
    }
  }

  function handleDownloadPdf() {
    if (!meetingId) return;
    window.open(meetingProtocolPdfUrl(meetingId), "_blank");
  }

  // --- Agenda item (TOP) handlers ---

  async function handleCreateTop(e: React.FormEvent) {
    e.preventDefault();
    if (!meetingId) return;
    setTopSaving(true);
    setActionError(null);
    try {
      await createAgendaItem(meetingId, {
        meeting_id: meetingId,
        title: topTitle,
        description: topDescription || null,
      });
      setTopTitle("");
      setTopDescription("");
      setShowTopForm(false);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: TOPs können nach Durchführung der Versammlung nicht mehr hinzugefügt werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setTopSaving(false);
    }
  }

  function startEditTop(item: AgendaItem) {
    setEditingTopId(item.id);
    setEditTopTitle(item.title);
    setEditTopDescription(item.description ?? "");
  }

  async function saveEditTop() {
    if (!editingTopId) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const body: Record<string, string | null> = {};
      body.title = editTopTitle;
      body.description = editTopDescription || null;
      await updateAgendaItem(editingTopId, body);
      setEditingTopId(null);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: TOPs können nach Durchführung der Versammlung nicht mehr bearbeitet werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  async function handleDeleteTop(itemId: string) {
    const confirmed = await confirm({
      title: "TOP löschen?",
      description: "Beschlüsse zu diesem TOP bleiben erhalten und stehen danach unter „Beschluss (ohne TOP)“.",
      action: "Löschen bestätigen",
      destructive: true,
    });
    if (!confirmed) return;
    setActionError(null);
    try {
      await deleteAgendaItem(itemId);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: TOPs können nach Durchführung der Versammlung nicht mehr gelöscht werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    }
  }

  // --- Resolution handlers ---

  function openResolutionForm(agendaItemId?: string) {
    if (!meetingId) return;
    setResForm({
      ...emptyResolutionForm(meetingId),
      agenda_item_id: agendaItemId ?? null,
    });
    setShowMeaFields(false);
    setMeaRefusal(null);
    setShowResolutionForm(true);
    setActionError(null);
  }

  /** A votes field of the resolution form: it keeps what was typed and drops its own refusal at the next keystroke. */
  const meaInput = (field: (typeof MEA_FIELDS)[number]["field"]) => ({
    value: resForm[field] ?? "",
    "data-refusal": meaRefusal?.field === field ? meaRefusal.message : undefined,
    "aria-invalid": meaRefusal?.field === field,
    "aria-describedby": meaRefusal?.field === field ? "mea-refusal" : undefined,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      setResForm({ ...resForm, [field]: e.target.value || null });
      if (meaRefusal?.field === field) setMeaRefusal(null);
    },
  });

  const meaAlert = (field: (typeof MEA_FIELDS)[number]["field"]) => meaRefusal?.field === field
    && <p id="mea-refusal" role="alert" className="error-text">{meaRefusal.message}</p>;

  async function handleCreateResolution(e: React.FormEvent) {
    e.preventDefault();
    const body = { ...resForm };
    for (const { field, label } of MEA_FIELDS) {
      const typed = resForm[field]?.trim();
      const votes = typed ? parseGermanQuantity(typed) : null;
      if (typed && votes === null) {
        setShowMeaFields(true);
        setMeaRefusal({ field, message: quantityMessage(label) });
        return;
      }
      body[field] = votes;
    }
    setResSaving(true);
    setActionError(null);
    try {
      await createResolution(body);
      setShowResolutionForm(false);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: Beschlüsse können nach Durchführung nicht mehr hinzugefügt werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setResSaving(false);
    }
  }

  async function handleDeleteResolution(resId: string) {
    const confirmed = await confirm({
      title: "Beschluss löschen?",
      description: "Der Beschluss wird endgültig gelöscht. Ein Beschluss, der schon in der Beschluss-Sammlung steht, kann nicht gelöscht werden.",
      action: "Löschen bestätigen",
      destructive: true,
    });
    if (!confirmed) return;
    setActionError(null);
    try {
      await deleteResolution(resId);
      reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: Beschlüsse können nach Durchführung nicht mehr gelöscht werden.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    }
  }

  async function handleRegisterTransfer(resolutionId: string) {
    setActionError(null);
    setActionLoading(true);
    try {
      await enterIntoRegister(resolutionId);
      setRegisteredResolutions((prev) => new Set(prev).add(resolutionId));
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(
          "Fehler: Dieser Beschluss wurde bereits in die Beschluss-Sammlung übernommen.",
        );
      } else {
        setActionError(errorMessage(err));
      }
    } finally {
      setActionLoading(false);
    }
  }

  // --- Helpers ---

  function getTopTitle(agendaItemId: string | null): string {
    if (!agendaItemId) return "(kein TOP zugeordnet)";
    const item = agendaItems.find((a) => a.id === agendaItemId);
    return item ? `TOP ${item.item_number}: ${item.title}` : "—";
  }

  function resolutionsForTop(topId: string): Resolution[] {
    return resolutions.filter((r) => r.agenda_item_id === topId);
  }

  function resolutionsWithoutTop(): Resolution[] {
    return resolutions.filter((r) => !r.agenda_item_id);
  }

  // --- Render ---

  if (loading) return <ListState loading error={null} retry={reload} empty={null} />;
  // A failed load keeps the way back and the title of the page around the failure.
  if (!meeting) return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <p><ListBackLink to="/versammlungen" className="link">&larr; Alle Versammlungen</ListBackLink></p>
      <h1>Versammlung</h1>
      <ListState flush loading={false} error={error ?? "Versammlung nicht gefunden."} retry={reload} empty={null} />
    </div>
  );

  return (
    <div className="weg-page grid gap-6 [&>*]:!my-0">
      <p>
        <ListBackLink to="/versammlungen" className="link">
          &larr; Alle Versammlungen
        </ListBackLink>
      </p>

      <h1>
        Versammlung {formatDate(meeting.meeting_date)}{" "}
        <span className={`badge align-middle ${STATUS_CSS[meeting.status] ?? ""}`}>
          {STATUS_LABELS[meeting.status] ?? "Unbekannter Status"}
        </span>
      </h1>

      {actionError && (
        <Notice tone="error">
          <strong>Fehler:</strong> {actionError}
        </Notice>
      )}

      {meeting.invitation_short_notice && (
        <Notice tone="warning">
          Hinweis: Weniger als drei Wochen bis zur Versammlung (§ 24 Abs. 4 WEG).
          Zugang und Einhaltung der Einladungsfrist sind gesondert zu prüfen.
        </Notice>
      )}

      {/* Held notice */}
      {isHeld && (
        <Notice tone="info">
          Diese Versammlung ist als durchgeführt markiert.
          TOPs und Beschlüsse sind nicht mehr änderbar.
          Nur das Protokoll kann noch bearbeitet werden.
        </Notice>
      )}

      {/* Overview card */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <h2>Übersicht</h2>
        <DataTable>
          <tbody>
            <tr>
              <th scope="row">Objekt</th>
              <td><BreakableText>{getPropertyName(meeting.property_id)}</BreakableText></td>
            </tr>
            <tr>
              <th scope="row">Datum</th>
              <td>{formatDate(meeting.meeting_date)}</td>
            </tr>
            <tr>
              <th scope="row">Typ</th>
              <td>
                {MEETING_TYPE_LABELS[meeting.meeting_type] ?? "Unbekannter Typ"}
              </td>
            </tr>
            <tr>
              <th scope="row">Ort</th>
              <td><BreakableText>{meeting.location || "—"}</BreakableText></td>
            </tr>
            <tr>
              <th scope="row">Status</th>
              <td>
                <span className={`badge ${STATUS_CSS[meeting.status] ?? ""}`}>
                  {STATUS_LABELS[meeting.status] ?? "Unbekannter Status"}
                </span>
              </td>
            </tr>
          </tbody>
        </DataTable>
      </div>

      {/* Invitation text */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <div className={headerRow}>
          <h2>Einladungstext</h2>
          {isPlanned && !editingInvitation && (
            <button
              className="btn btn--small"
              onClick={() => {
                setInvitationDraft(meeting.invitation_text ?? "");
                setEditingInvitation(true);
              }}
            >
              Bearbeiten
            </button>
          )}
        </div>
        {editingInvitation ? (
          <div className="grid gap-4 [&>*]:!my-0">
            <textarea
              rows={5}
              className="w-full"
              value={invitationDraft}
              onChange={(e) => setInvitationDraft(e.target.value)}
            />
            <div className="actions">
              <button
                className="btn btn--primary"
                onClick={saveInvitation}
                disabled={actionLoading}
              >
                Speichern
              </button>
              <button
                className="btn"
                onClick={() => setEditingInvitation(false)}
              >
                Abbrechen
              </button>
            </div>
          </div>
        ) : (
          <p className={meeting.invitation_text ? "whitespace-pre-wrap" : "whitespace-pre-wrap text-muted-foreground"}>
            <BreakableText>{meeting.invitation_text || "Kein Einladungstext hinterlegt."}</BreakableText>
          </p>
        )}
      </div>

      {meeting.id === meetingId && <MailDispatch kind="invitation" documentId={meeting.id} />}

      {/* Protocol text */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <div className={headerRow}>
          <h2>Protokoll (Niederschrift)</h2>
          {!editingProtocol && (
            <button
              className="btn btn--small"
              onClick={() => {
                setProtocolDraft(meeting.protocol_text ?? "");
                setEditingProtocol(true);
              }}
            >
              Bearbeiten
            </button>
          )}
        </div>
        {editingProtocol ? (
          <div className="grid gap-4 [&>*]:!my-0">
            <textarea
              rows={8}
              className="w-full"
              value={protocolDraft}
              onChange={(e) => setProtocolDraft(e.target.value)}
            />
            <div className="actions">
              <button
                className="btn btn--primary"
                onClick={saveProtocol}
                disabled={actionLoading}
              >
                Speichern
              </button>
              <button
                className="btn"
                onClick={() => setEditingProtocol(false)}
              >
                Abbrechen
              </button>
            </div>
          </div>
        ) : (
          <p className={meeting.protocol_text ? "whitespace-pre-wrap" : "whitespace-pre-wrap text-muted-foreground"}>
            <BreakableText>{meeting.protocol_text || "Noch kein Protokoll erfasst."}</BreakableText>
          </p>
        )}
      </div>

      {/* Agenda Items (TOPs) */}
      <div className="card grid gap-4 [&>*]:!my-0">
        <div className={headerRow}>
          <h2>Tagesordnungspunkte (TOPs)</h2>
          {isPlanned && (
            <button
              className="btn btn--small"
              onClick={() => setShowTopForm(true)}
            >
              + TOP hinzufügen
            </button>
          )}
        </div>

        {showTopForm && (
          <form
            onSubmit={handleCreateTop}
            className="form-grid"
          >
            <label>
              Titel *
              <input
                type="text"
                required
                value={topTitle}
                onChange={(e) => setTopTitle(e.target.value)}
                placeholder="z. B. Genehmigung der Jahresabrechnung"
              />
            </label>
            <label>
              Beschreibung
              <input
                type="text"
                value={topDescription}
                onChange={(e) => setTopDescription(e.target.value)}
              />
            </label>
            <div className="actions form-full-width">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={topSaving}
              >
                {topSaving ? "Speichern…" : "TOP anlegen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setShowTopForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        )}

        {agendaItems.length === 0 ? (
          <ListState flush loading={false} error={null} empty="Keine Tagesordnungspunkte vorhanden." />
        ) : (
          <div className="grid gap-4 [&>*]:!my-0">
            {agendaItems.map((item) => (
              <div
                key={item.id} className="border-b border-border py-4"
              >
                {editingTopId === item.id ? (
                  <div className="form-grid">
                    <label>
                      Titel *
                      <input
                        type="text"
                        value={editTopTitle}
                        onChange={(e) => setEditTopTitle(e.target.value)}
                      />
                    </label>
                    <label>
                      Beschreibung
                      <input
                        type="text"
                        value={editTopDescription}
                        onChange={(e) => setEditTopDescription(e.target.value)}
                      />
                    </label>
                    <div className="actions form-full-width">
                      <button
                        className="btn btn--primary btn--small"
                        onClick={saveEditTop}
                        disabled={actionLoading}
                      >
                        Speichern
                      </button>
                      <button
                        className="btn btn--small"
                        onClick={() => setEditingTopId(null)}
                      >
                        Abbrechen
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="grid gap-4 [&>*]:!my-0">
                    <div className="grid min-w-0 gap-2 [&>*]:!my-0">
                      <div className="min-w-0"><strong>TOP {item.item_number}:</strong> <BreakableText>{item.title}</BreakableText></div>
                      {item.description && (
                        <div className="text-sm text-muted-foreground">
                          <BreakableText>{item.description}</BreakableText>
                        </div>
                      )}
                      {/* Resolutions under this TOP */}
                      {resolutionsForTop(item.id).length > 0 && (
                        <div className="grid gap-4 [&>*]:!my-0">
                          {resolutionsForTop(item.id).map((res) => (
                            <div
                              key={res.id} className="grid gap-2 border border-border p-4 text-sm [&>*]:!my-0"
                            >
                              <div>
                                <span className={`badge ${RESULT_CSS[res.result] ?? ""}`}>
                                  {RESULT_LABELS[res.result] ?? "Unbekanntes Ergebnis"}
                                </span>
                              </div>
                              <div className="whitespace-pre-wrap"><BreakableText>{res.wording}</BreakableText></div>
                              <div className="text-sm text-muted-foreground">
                                Ja: {res.votes_yes} / Nein: {res.votes_no} / Enthaltung: {res.votes_abstain}
                                {res.votes_yes_mea && (
                                  <span> | MEA Ja: {formatMeaNumber(res.votes_yes_mea)}</span>
                                )}
                                {res.votes_no_mea && (
                                  <span> | MEA Nein: {formatMeaNumber(res.votes_no_mea)}</span>
                                )}
                                {res.votes_abstain_mea && (
                                  <span> | MEA Enthaltung: {formatMeaNumber(res.votes_abstain_mea)}</span>
                                )}
                                {res.majority_type && (
                                  <span> | Mehrheitsart: <BreakableText>{res.majority_type}</BreakableText></span>
                                )}
                              </div>
                              <div className="actions">
                                {isHeld && (
                                  <button
                                    className="btn btn--small"
                                    disabled={
                                      actionLoading ||
                                      registeredResolutions.has(res.id)
                                    }
                                    onClick={() =>
                                      handleRegisterTransfer(res.id)
                                    }
                                  >
                                    {registeredResolutions.has(res.id)
                                      ? "Übernommen"
                                      : "In Beschluss-Sammlung"}
                                  </button>
                                )}
                                {isPlanned && (
                                  <button
                                    className="btn btn--danger btn--small"
                                    onClick={() =>
                                      handleDeleteResolution(res.id)
                                    }
                                  >
                                    Löschen
                                  </button>
                                )}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                    <div className="actions">
                      {isPlanned && (
                        <>
                          <button
                            className="btn btn--small"
                            onClick={() => openResolutionForm(item.id)}
                          >
                            + Beschluss
                          </button>
                          <button
                            className="btn btn--small"
                            onClick={() => startEditTop(item)}
                          >
                            Bearbeiten
                          </button>
                          <button
                            className="btn btn--danger btn--small"
                            onClick={() => handleDeleteTop(item.id)}
                          >
                            Löschen
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Resolutions without TOP */}
      {resolutionsWithoutTop().length > 0 && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Beschlüsse ohne TOP-Zuordnung</h2>
          {resolutionsWithoutTop().map((res) => (
            <div
              key={res.id} className="grid gap-2 border border-border p-4 text-sm [&>*]:!my-0"
            >
              <div>
                <span className={`badge ${RESULT_CSS[res.result] ?? ""}`}>
                  {RESULT_LABELS[res.result] ?? "Unbekanntes Ergebnis"}
                </span>
              </div>
              <div className="whitespace-pre-wrap"><BreakableText>{res.wording}</BreakableText></div>
              <div className="text-sm text-muted-foreground">
                Ja: {res.votes_yes} / Nein: {res.votes_no} / Enthaltung: {res.votes_abstain}
                {res.votes_yes_mea && <span> | MEA Ja: {formatMeaNumber(res.votes_yes_mea)}</span>}
                {res.votes_no_mea && <span> | MEA Nein: {formatMeaNumber(res.votes_no_mea)}</span>}
                {res.votes_abstain_mea && <span> | MEA Enthaltung: {formatMeaNumber(res.votes_abstain_mea)}</span>}
                {res.majority_type && <span> | Mehrheitsart: <BreakableText>{res.majority_type}</BreakableText></span>}
              </div>
              <div className="actions">
                {isHeld && (
                  <button
                    className="btn btn--small"
                    disabled={actionLoading || registeredResolutions.has(res.id)}
                    onClick={() => handleRegisterTransfer(res.id)}
                  >
                    {registeredResolutions.has(res.id)
                      ? "Übernommen"
                      : "In Beschluss-Sammlung"}
                  </button>
                )}
                {isPlanned && (
                  <button
                    className="btn btn--danger btn--small"
                    onClick={() => handleDeleteResolution(res.id)}
                  >
                    Löschen
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Resolution creation form */}
      {showResolutionForm && (
        <div className="card grid gap-4 [&>*]:!my-0">
          <h2>Neuen Beschluss erfassen</h2>
          <p className="text-sm text-muted-foreground">
            Zu: <BreakableText>{getTopTitle(resForm.agenda_item_id ?? null)}</BreakableText>
          </p>
          <form ref={resolutionForm} onSubmit={handleCreateResolution} className="select-caption-grid form-grid">
            <label className="form-full-width">
              Beschlusswortlaut *
              <textarea
                rows={3}
                required
                value={resForm.wording}
                onChange={(e) =>
                  setResForm({ ...resForm, wording: e.target.value })
                }
                placeholder="Der genaue Wortlaut des Beschlusses"
              />
            </label>
            <label>
              Stimmen Ja *
              <input
                type="number"
                min="0"
                required
                value={resForm.votes_yes}
                onChange={(e) =>
                  setResForm({
                    ...resForm,
                    votes_yes: parseInt(e.target.value, 10) || 0,
                  })
                }
              />
            </label>
            <label>
              Stimmen Nein *
              <input
                type="number"
                min="0"
                required
                value={resForm.votes_no}
                onChange={(e) =>
                  setResForm({
                    ...resForm,
                    votes_no: parseInt(e.target.value, 10) || 0,
                  })
                }
              />
            </label>
            <label>
              Enthaltungen *
              <input
                type="number"
                min="0"
                required
                value={resForm.votes_abstain}
                onChange={(e) =>
                  setResForm({
                    ...resForm,
                    votes_abstain: parseInt(e.target.value, 10) || 0,
                  })
                }
              />
            </label>
            <label>
              Ergebnis *
              <Select
                required
                value={resForm.result}
                onChange={(e) =>
                  setResForm({ ...resForm, result: e.target.value })
                }
              >
                <option value="ANGENOMMEN">Angenommen</option>
                <option value="ABGELEHNT">Abgelehnt</option>
              </Select>
            </label>
            <label>
              Mehrheitsart
              <input
                type="text"
                value={resForm.majority_type ?? ""}
                onChange={(e) =>
                  setResForm({
                    ...resForm,
                    majority_type: e.target.value || null,
                  })
                }
                placeholder="z. B. einfache Mehrheit"
              />
            </label>
            <label>
              TOP-Zuordnung
              <Select
                value={resForm.agenda_item_id ?? ""}
                onChange={(e) =>
                  setResForm({
                    ...resForm,
                    agenda_item_id: e.target.value || null,
                  })
                }
              >
                <option value="">Ohne TOP</option>
                {agendaItems.map((a) => (
                  <option key={a.id} value={a.id}>
                    TOP {a.item_number}: {a.title}
                  </option>
                ))}
              </Select>
            </label>

            {/* MEA toggle */}
            <div className="actions form-full-width">
              <button
                type="button"
                className="btn btn--small"
                onClick={() => setShowMeaFields(!showMeaFields)}
              >
                {showMeaFields
                  ? "MEA-Stimmen ausblenden"
                  : "MEA-Stimmen anzeigen (optional)"}
              </button>
            </div>

            {showMeaFields && (
              <>
                <div className="grid content-start gap-[6px] [&>*]:!my-0">
                  <label>
                    MEA Ja
                    <input type="text" inputMode="decimal" placeholder="z. B. 520" {...meaInput("votes_yes_mea")} />
                  </label>
                  {meaAlert("votes_yes_mea")}
                </div>
                <div className="grid content-start gap-[6px] [&>*]:!my-0">
                  <label>
                    MEA Nein
                    <input type="text" inputMode="decimal" placeholder="z. B. 180" {...meaInput("votes_no_mea")} />
                  </label>
                  {meaAlert("votes_no_mea")}
                </div>
                <div className="grid content-start gap-[6px] [&>*]:!my-0">
                  <label>
                    MEA Enthaltung
                    <input type="text" inputMode="decimal" placeholder="z. B. 300" {...meaInput("votes_abstain_mea")} />
                  </label>
                  {meaAlert("votes_abstain_mea")}
                </div>
              </>
            )}

            <div className="actions form-full-width">
              <button
                type="submit"
                className="btn btn--primary"
                disabled={resSaving}
              >
                {resSaving ? "Speichern…" : "Beschluss erfassen"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setShowResolutionForm(false)}
              >
                Abbrechen
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Action buttons */}
      <div className="actions">
        {isPlanned && (
          <>
            <button
              className="btn btn--primary"
              onClick={handleMarkHeld}
              disabled={actionLoading}
            >
              {actionLoading
                ? "Markieren…"
                : "Als durchgeführt markieren"}
            </button>
            <button
              className="btn"
              onClick={() => openResolutionForm()}
            >
              + Beschluss (ohne TOP)
            </button>
            <button
              className="btn btn--danger"
              onClick={handleDelete}
              disabled={actionLoading}
            >
              Versammlung löschen
            </button>
          </>
        )}
        <button className="btn" onClick={() => {
          if (meetingId) window.open(meetingInvitationPdfUrl(meetingId), "_blank", "noopener,noreferrer");
        }}>
          Einladung als PDF
        </button>
        <button className="btn" onClick={handleDownloadPdf}>
          Niederschrift-PDF
        </button>
      </div>
    </div>
  );
}
