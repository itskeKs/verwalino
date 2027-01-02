import { Select } from "../components/ui/select";
import { BreakableText } from "../components/ui/BreakableText";
import { DataTable } from "../components/ui/table";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { AdminOnlyNotice } from "../components/AdminOnlyNotice";
import React from "react";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "../components/ui/dialog";
import { createUser, createUserInvitation, listUserInvitations, resetUserPassword, resetUserSecondFactor, resendUserInvitation, revokeUserInvitation, updateUser } from "../api/endpoints";
import { api, ApiError, errorMessage, getLastErrorRequestId } from "../api/client";
import { useDeploymentMode } from "../auth/useDeploymentMode";
import { formatDateTime } from "../lib/format";
import { ROLE_LABELS } from "../lib/roles";
import { Button } from "../components/ui/button";
import type { User, UserInvitation, UserRole } from "../api/types";
import { OrganizationDataCard } from "../components/OrganizationDataCard";

const roles: { value: UserRole; label: string }[] = (["CLERK", "READ_ONLY", "OWNER_ADMIN"] as const)
  .map(value => ({ value, label: ROLE_LABELS[value] }));
function isUserRole(role: string | null | undefined): role is UserRole {
  return roles.some(option => option.value === role);
}

function useMutationGuard() {
  const mountedRef = React.useRef(false);
  const busyRef = React.useRef(false);
  React.useEffect(() => {
    mountedRef.current = true;
    return () => { mountedRef.current = false; };
  }, []);
  return { mountedRef, busyRef };
}

function CreateUserForm({ onSuccess }: { onSuccess: (email: string) => void }) {
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [displayName, setDisplayName] = React.useState("");
  const [role, setRole] = React.useState("CLERK");
  const [error, setError] = React.useState("");
  const [creating, setCreating] = React.useState(false);
  const { mountedRef, busyRef } = useMutationGuard();

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busyRef.current || !mountedRef.current) return;
    setError("");
    if (!email || password.length < 12 || password.length > 128) {
      setError("E-Mail und ein Passwort mit 12 bis 128 Zeichen sind erforderlich."); return;
    }
    busyRef.current = true;
    setCreating(true);
    try {
      await createUser(email, password, displayName, role);
      if (!mountedRef.current) return;
      setEmail(""); setPassword(""); setDisplayName(""); setRole("CLERK");
      onSuccess(email);
    } catch (err: unknown) {
      if (mountedRef.current) setError(errorMessage(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setCreating(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="card grid gap-4 [&>*]:!my-0">
      <h3>Neuen Benutzer anlegen</h3>
      <fieldset disabled={creating} className="m-0 min-w-0 border-0 p-0">
        <div className="select-caption-grid form-grid [&>*]:!my-0">
          <label className="select-caption-stack">E-Mail *
            <input type="email" placeholder="E-Mail *" value={email} onChange={e => setEmail(e.target.value)} required />
          </label>
          <label className="select-caption-stack">Name
            <input type="text" placeholder="Name" value={displayName} onChange={e => setDisplayName(e.target.value)} />
          </label>
          <label className="select-caption-stack">Startpasswort *
            <input type="password" autoComplete="new-password" minLength={12} maxLength={128} placeholder="Startpasswort *" value={password} onChange={e => setPassword(e.target.value)} required />
          </label>
          <label className="select-caption-stack">Rolle
            <Select value={role} onChange={e => setRole(e.target.value)}>
              {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
          </label>
          {error && <div className="form-full-width"><Notice tone="error" inView>{error}</Notice></div>}
          <div className="form-actions form-full-width">
            <Button type="submit" disabled={creating}>
              {creating ? "Erstelle…" : "Benutzer anlegen"}
            </Button>
          </div>
        </div>
      </fieldset>
    </form>
  );
}

function InviteUserForm({ onSuccess }: { onSuccess: () => void }) {
  const [email, setEmail] = React.useState("");
  const [role, setRole] = React.useState("CLERK");
  const [error, setError] = React.useState("");
  const [notice, setNotice] = React.useState("");
  const [inviting, setInviting] = React.useState(false);
  const { mountedRef, busyRef } = useMutationGuard();

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (busyRef.current || !mountedRef.current) return;
    setError(""); setNotice("");
    if (!email) {
      setError("Eine E-Mail-Adresse ist erforderlich."); return;
    }
    busyRef.current = true;
    setInviting(true);
    try {
      await createUserInvitation(email, role);
      if (!mountedRef.current) return;
      setEmail(""); setRole("CLERK");
      setNotice(`Einladung an ${email} versendet.`);
      onSuccess();
    } catch (err: unknown) {
      if (mountedRef.current) setError(errorMessage(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setInviting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="card grid gap-4 [&>*]:!my-0">
      <div className="grid gap-2 [&>*]:!my-0">
        <h3>Benutzer einladen</h3>
        <p>Der Nutzer erhält eine E-Mail mit einem Link, über den er sein Passwort festlegt. Der Link ist 72 Stunden gültig.</p>
      </div>
      {notice && <Notice tone="success" confirmation onClose={() => setNotice("")}><BreakableText>{notice}</BreakableText></Notice>}
      <fieldset disabled={inviting} className="m-0 min-w-0 border-0 p-0">
        <div className="select-caption-grid form-grid [&>*]:!my-0">
          <label className="select-caption-stack">E-Mail *
            <input type="email" placeholder="E-Mail *" value={email} onChange={e => setEmail(e.target.value)} required />
          </label>
          <label className="select-caption-stack">Rolle
            <Select value={role} onChange={e => setRole(e.target.value)}>
              {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
          </label>
          {error && <div className="form-full-width"><Notice tone="error" inView>{error}</Notice></div>}
          <div className="form-actions form-full-width">
            <Button type="submit" disabled={inviting}>
              {inviting ? "Lade…" : "Einladung senden"}
            </Button>
          </div>
        </div>
      </fieldset>
    </form>
  );
}

function PendingInvitations({ reloadToken }: { reloadToken: number }) {
  // Null while the list loads: an empty list is only said of one that arrived.
  const [invitations, setInvitations] = React.useState<UserInvitation[] | null>(null);
  const [loadError, setLoadError] = React.useState("");
  // A refused row action says so in its row: the top of the list is out of sight from the lower rows.
  const [refused, setRefused] = React.useState<{ id: string; text: string } | null>(null);
  const [notice, setNotice] = React.useState("");
  const { mountedRef, busyRef } = useMutationGuard();

  const reload = React.useCallback(async () => {
    try {
      setInvitations(await listUserInvitations());
      setLoadError("");
    } catch (err: unknown) {
      setInvitations([]);
      setLoadError(errorMessage(err));
    }
  }, []);
  React.useEffect(() => { void reload(); }, [reload, reloadToken]);
  function retry() {
    setInvitations(null); setLoadError("");
    void reload();
  }

  async function resend(invitation: UserInvitation) {
    if (busyRef.current || !mountedRef.current) return;
    busyRef.current = true; setRefused(null); setNotice("");
    try {
      await resendUserInvitation(invitation.id);
      if (!mountedRef.current) return;
      setNotice(`Einladung an ${invitation.email} erneut gesendet.`);
      await reload();
    } catch (err: unknown) {
      if (mountedRef.current) setRefused({ id: invitation.id, text: errorMessage(err) });
    } finally {
      busyRef.current = false;
    }
  }

  async function revoke(invitation: UserInvitation) {
    if (busyRef.current || !mountedRef.current) return;
    busyRef.current = true; setRefused(null); setNotice("");
    try {
      await revokeUserInvitation(invitation.id);
      if (!mountedRef.current) return;
      setNotice(`Einladung an ${invitation.email} widerrufen.`);
      await reload();
    } catch (err: unknown) {
      if (mountedRef.current) setRefused({ id: invitation.id, text: errorMessage(err) });
    } finally {
      busyRef.current = false;
    }
  }

  return <div className="card grid gap-4 [&>*]:!my-0">
    <h3>Offene Einladungen</h3>
    {notice && <Notice tone="success" confirmation onClose={() => setNotice("")}><BreakableText>{notice}</BreakableText></Notice>}
    {loadError ? <ListState loading={false} error={loadError} retry={retry} empty={null} />
      : !invitations?.length ? <ListState flush loading={!invitations} error={null} empty="Keine offenen Einladungen." /> : <DataTable wide="xl">
      <thead><tr><th>E-Mail</th><th>Rolle</th><th>Link gültig bis</th><th>Aktion</th></tr></thead>
      <tbody>{invitations.map(invitation => <tr key={invitation.id}>
        <td><BreakableText>{invitation.email}</BreakableText></td>
        <td>{roles.find(option => option.value === invitation.role)?.label ?? "Unbekannt"}</td>
        <td>{formatDateTime(invitation.expires_at)}</td>
        <td>{refused?.id === invitation.id && <div className="pb-2"><Notice tone="error" inView>{refused.text}</Notice></div>}<div className="actions [&>*]:!my-0">
          <button type="button" className="btn" onClick={() => void resend(invitation)}>Erneut senden</button>
          <button type="button" className="btn" onClick={() => void revoke(invitation)}>Widerrufen</button>
        </div></td>
      </tr>)}</tbody>
    </DataTable>}
  </div>;
}

function InvitationSection() {
  const deployment = useDeploymentMode();
  const [reloadToken, setReloadToken] = React.useState(0);
  if (!deployment.mailAvailable) return null;
  return <>
    <InviteUserForm onSuccess={() => setReloadToken(token => token + 1)} />
    <PendingInvitations reloadToken={reloadToken} />
  </>;
}

type UserAction = { user: User; mode: "edit" | "reset" } | { user: User; mode: "reset-second-factor" };

function UserActionDialog({ action, actorId, onClose, onSuccess }: {
  action: Extract<UserAction, { mode: "edit" | "reset" }>; actorId: string; onClose: () => void; onSuccess: () => void;
}) {
  const { user, mode } = action;
  const self = user.id === actorId;
  const initialRole = isUserRole(user.role) ? user.role : "";
  const [role, setRole] = React.useState<UserRole | "">(initialRole);
  const [active, setActive] = React.useState(user.is_active);
  const [confirmed, setConfirmed] = React.useState(false);
  const [password, setPassword] = React.useState("");
  const [error, setError] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const { mountedRef, busyRef } = useMutationGuard();
  const title = mode === "edit" ? "Benutzer bearbeiten" : "Passwort zurücksetzen";
  const changed = role !== initialRole || active !== user.is_active;
  const deactivating = user.is_active && !active;
  const valid = mode === "reset" ? password.length >= 12 && password.length <= 128
    : !self && changed && (!deactivating || confirmed);

  function close() {
    if (busyRef.current) return;
    setPassword("");
    onClose();
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!mountedRef.current || busyRef.current || !valid) return;
    busyRef.current = true;
    setSaving(true);
    setError("");
    try {
      if (mode === "reset") await resetUserPassword(user.id, password);
      else {
        const patch: { role?: UserRole; is_active?: boolean } = {};
        if (role && role !== initialRole) patch.role = role;
        if (active !== user.is_active) patch.is_active = active;
        await updateUser(user.id, patch);
      }
      if (!mountedRef.current) return;
      setPassword("");
      onSuccess();
      onClose();
    } catch (err: unknown) {
      if (mountedRef.current) setError(errorMessage(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open) close(); }}>
    <DialogContent onEscapeKeyDown={event => { if (busyRef.current) event.preventDefault(); }} onInteractOutside={event => { if (busyRef.current) event.preventDefault(); }}>
      <DialogTitle>{title}</DialogTitle>
      <DialogDescription className="break-words"><BreakableText>{user.display_name || "Ohne Namen"}</BreakableText> · <BreakableText>{user.email}</BreakableText></DialogDescription>
      <form onSubmit={submit} className="grid gap-4 [&>*]:!my-0">
        {error && <Notice tone="error" inView>{error}</Notice>}
        <fieldset disabled={saving} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          {mode === "edit" ? <>
            <label className="select-caption-stack">Rolle<Select value={role} disabled={self} onChange={event => {
              const value = event.target.value;
              if (isUserRole(value)) setRole(value);
            }}>
              {!initialRole && <option value="" disabled>Keine bekannte Rolle</option>}
              {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select></label>
            <label><input type="checkbox" checked={active} disabled={self} onChange={event => { setActive(event.target.checked); setConfirmed(false); }} />Aktiv</label>
            {self && <p>Die eigene Admin-Rolle und der eigene Aktivstatus können hier nicht geändert werden. Der Server verhindert Selbstherabstufung und Selbstdeaktivierung.</p>}
            {deactivating && !self && <label><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} /><span>Deaktivierung bestätigen: <BreakableText>{user.email}</BreakableText> verliert den Zugang.</span></label>}
          </> : <>
            <div className="grid gap-2 [&>*]:!my-0">
              <label className="select-caption-stack">Neues Passwort<input type="password" autoComplete="new-password" value={password} minLength={12} maxLength={128} required onChange={event => setPassword(event.target.value)} /></label>
              <p>12 bis 128 Zeichen. Das Passwort wird nicht angezeigt oder automatisch zugestellt.</p>
            </div>
            {self && <p>Das Zurücksetzen des eigenen Passworts beendet die aktuelle Sitzung. Danach ist eine erneute Anmeldung erforderlich.</p>}
          </>}
          <div className="actions">
            <Button type="submit" disabled={saving || !valid}>{mode === "edit" ? "Änderungen speichern" : "Passwort zurücksetzen"}</Button>
            <Button type="button" variant="outline" disabled={saving} onClick={close}>Abbrechen</Button>
          </div>
        </fieldset>
      </form>
    </DialogContent>
  </Dialog>;
}

// Confirmation of the audited second-factor reset: the kit dialog with a named
// consequence, like the delete confirmation (issue #208). The account may have no factor, and only
// the hosted offer demands one at the next sign-in and ends the sessions.
function ResetSecondFactorDialog({ user, hosted, onClose, onReset }: {
  user: User; hosted: boolean; onClose: () => void; onReset: (user: User) => void;
}) {
  const [error, setError] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const { mountedRef, busyRef } = useMutationGuard();

  function close() {
    if (!busyRef.current) onClose();
  }

  async function confirm() {
    if (!mountedRef.current || busyRef.current) return;
    busyRef.current = true;
    setSaving(true);
    setError("");
    try {
      await resetUserSecondFactor(user.id);
      if (!mountedRef.current) return;
      onReset(user);
      onClose();
    } catch (err: unknown) {
      if (mountedRef.current) setError(errorMessage(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open) close(); }}>
    <DialogContent onEscapeKeyDown={event => { if (busyRef.current) event.preventDefault(); }} onInteractOutside={event => { if (busyRef.current) event.preventDefault(); }}>
      <DialogTitle>Zweiten Faktor zurücksetzen</DialogTitle>
      <DialogDescription>
        Ein für <BreakableText>{user.display_name || user.email}</BreakableText> eingerichteter zweiter Faktor wird entfernt, und die zugehörigen Wiederherstellungscodes verfallen.
        {hosted && " Bei der nächsten Anmeldung richtet die Person einen neuen zweiten Faktor ein. Ihre bestehenden Sitzungen enden sofort."}
        {" "}Die Aktion wird im Prüfprotokoll festgehalten.
        {!user.is_active && <> Das Konto von <BreakableText>{user.display_name || user.email}</BreakableText> ist deaktiviert: Die Person kann sich erst nach einer Reaktivierung wieder anmelden{hosted && " und den zweiten Faktor dann neu einrichten"}.</>}
      </DialogDescription>
      {error ? <Notice tone="error" inView>{error}</Notice> : null}
      <DialogFooter>
        <Button disabled={saving} onClick={close}>Abbrechen</Button>
        <Button variant="destructive" disabled={saving} onClick={() => void confirm()}>{saving ? "Wird zurückgesetzt …" : "Zweiten Faktor zurücksetzen"}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}

function ProblemReport() {
  const [open, setOpen] = React.useState(false);
  return <>
    <Button variant="outline" onClick={() => setOpen(true)}>Problem melden</Button>
    {open && <ProblemReportDialog onClose={() => setOpen(false)} />}
  </>;
}

function ProblemReportDialog({ onClose }: { onClose: () => void }) {
  const [supportUrl, setSupportUrl] = React.useState<string | null>(null);
  const [linkError, setLinkError] = React.useState("");
  const [error, setError] = React.useState("");
  const [downloaded, setDownloaded] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const { mountedRef, busyRef } = useMutationGuard();
  const requestId = getLastErrorRequestId();
  React.useEffect(() => {
    let active = true;
    api.get<{ support_url: string }>("/api/admin/diagnostics").then(result => {
      if (active) setSupportUrl(result.support_url);
    }).catch(() => { if (active) setLinkError("Der Link zum Issue-Tracker konnte nicht geladen werden. Bitte öffnen Sie den Dialog erneut."); });
    return () => { active = false; };
  }, []);

  async function download() {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true); setError(""); setDownloaded(false);
    try {
      const blob = await api.getBlob("/api/admin/diagnostics", { method: "POST" });
      if (!mountedRef.current) return;
      const url = URL.createObjectURL(blob);
      try {
        const link = document.createElement("a");
        link.href = url;
        link.download = `verwalino-diagnostics-${new Date().toISOString().split("-").join("").split(":").join("").split(".").join("")}.tar.gz`;
        document.body.appendChild(link);
        link.click(); link.remove();
      } finally { URL.revokeObjectURL(url); }
      setDownloaded(true);
    } catch (reason) {
      if (mountedRef.current) setError(reason instanceof ApiError && [401, 403].includes(reason.status)
        ? "Sie benötigen eine aktive Sitzung als Inhaber/Admin. Bitte melden Sie sich erneut an."
        : "Das Diagnosepaket konnte nicht heruntergeladen werden. Bitte versuchen Sie es erneut.");
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(false);
    }
  }

  return <Dialog open onOpenChange={value => { if (!value) onClose(); }}>
    <DialogContent>
      <DialogTitle>Problem melden</DialogTitle>
      <DialogDescription>
        Das Paket enthält Version, Systeminformationen, Konfigurationsschlüssel mit Typ oder Länge,
        Funktionsschalter, sichtbare Datenbank-Zählwerte und technische Fehlerangaben mit Request-IDs.
        Namen, E-Mails, Adressen, Zugangsdaten, Konfigurationswerte und Anfrageinhalte sind ausgeschlossen.
      </DialogDescription>
      <div className="grid gap-4 [&>*]:!my-0">
        <p>Es wird nichts automatisch gesendet. Prüfen Sie das Paket und hängen Sie es Ihrer Meldung im Issue-Tracker oder einer E-Mail manuell an. Beschreiben Sie Ihre Schritte sowie das erwartete und tatsächliche Verhalten.</p>
        <p className="muted">Die Fehlerangaben stammen aus den laufenden API-Prozessen dieses Servers und Ihrer Organisation. Nach dem Neustart eines API-Prozesses können dessen Fehlerangaben fehlen. Containerzustände sind nur im Paket des Installers enthalten.</p>
        {requestId && <p>Letzter Fehler – Request-ID: <code><BreakableText>{requestId}</BreakableText></code></p>}
        {supportUrl && <p><a className="link" href={supportUrl} target="_blank" rel="noreferrer">Problem im Issue-Tracker melden</a></p>}
        {linkError && <Notice tone="error" inView>{linkError}</Notice>}
        {error && <Notice tone="error" inView>{error}</Notice>}
        {downloaded && <Notice tone="success">Der Download wurde gestartet. Senden Sie das Paket bei Bedarf manuell.</Notice>}
        <div className="actions"><Button disabled={busy} onClick={() => void download()}>{busy ? "Diagnosepaket wird erstellt…" : "Diagnosepaket herunterladen"}</Button></div>
      </div>
    </DialogContent>
  </Dialog>;
}

function UserAdministration({ actorId }: { actorId: string }) {
  const page = usePagedList<User>("/api/users/page");
  const [action, setAction] = React.useState<UserAction | null>(null);
  const [notice, setNotice] = React.useState("");
  const hosted = useDeploymentMode().mode === "hosted";
  return <>
    <div className="actions"><ProblemReport /></div>
    <InvitationSection />
    <CreateUserForm onSuccess={email => { page.reload(); setNotice(`Benutzer ${email} angelegt.`); }} />
    {notice && <Notice key={notice} tone="success" confirmation onClose={() => setNotice("")}><BreakableText>{notice}</BreakableText></Notice>}
    <ListSearch label="Benutzer suchen" onSearch={page.setQuery} />
    <div className="card grid gap-4 [&>*]:!my-0">
      {page.items.length === 0 && <ListState flush loading={page.loading && page.items.length === 0} error={page.error} retry={page.reload} empty="Keine Benutzer gefunden." />}
      {page.items.length > 0 && <DataTable wide="xl"><thead><tr><th>Name</th><th>E-Mail</th><th>Rolle</th><th>Status</th><th>Aktion</th></tr></thead>
        <tbody>{page.items.map(user => <tr key={user.id}>
          <td>{user.display_name ? <BreakableText>{user.display_name}</BreakableText> : "—"}</td><td><BreakableText>{user.email}</BreakableText></td>
          <td>{roles.find(option => option.value === user.role)?.label ?? (user.role ? "Unbekannt" : "—")}</td>
          <td>{user.is_active ? "Aktiv" : "Deaktiviert"}</td>
          <td><div className="actions [&>*]:!my-0">
            <button type="button" className="btn" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "edit" }); }}>Benutzer bearbeiten</button>
            <button type="button" className="btn" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "reset" }); }}>Passwort zurücksetzen</button>
            <button type="button" className="btn" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "reset-second-factor" }); }}>Zweiten Faktor zurücksetzen</button>
          </div></td>
        </tr>)}</tbody>
      </DataTable>}
    </div>
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} error={page.items.length ? page.error : null} />
    {action?.mode === "reset-second-factor"
      ? <ResetSecondFactorDialog user={action.user} hosted={hosted} onClose={() => setAction(null)}
          onReset={user => setNotice(`Für ${user.display_name || user.email} ist jetzt kein zweiter Faktor eingerichtet.${user.is_active
            ? hosted ? " Die Person richtet bei der nächsten Anmeldung einen ein." : ""
            : hosted ? " Das Konto ist deaktiviert; die Person richtet nach einer Reaktivierung bei der nächsten Anmeldung einen ein." : " Das Konto ist deaktiviert."}`)} />
      : action && <UserActionDialog action={action} actorId={actorId} onClose={() => setAction(null)} onSuccess={() => {
          page.reload();
          setNotice(action.mode === "edit" ? `Benutzer ${action.user.email} gespeichert.` : `Passwort von ${action.user.email} zurückgesetzt.`);
        }} />}
  </>;
}

export function UsersPage() {
  const { session } = useAuth();
  const { hash } = useLocation();
  const ownerAdmin = session?.role === "OWNER_ADMIN";
  React.useEffect(() => {
    if (ownerAdmin && hash === "#organization-data-title") {
      document.getElementById("organization-data-title")?.focus();
    }
  }, [hash, ownerAdmin]);

  return <div className="paged-list grid gap-6 [&>*]:!my-0 [&>.list-search]:!gap-2"><h1>Benutzer</h1>{session?.role === "OWNER_ADMIN"
    ? <React.Fragment key={`${session.organization_id}:${session.user_id}:${session.role}`}><OrganizationDataCard /><p><Link to="/berechtigungen">Berechtigungen verwalten</Link></p><UserAdministration actorId={session.user_id} /></React.Fragment> : <AdminOnlyNotice />}</div>;
}
