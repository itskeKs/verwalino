import { Select } from "../components/ui/select";
import React from "react";
import { Link, useLocation } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { usePagedList } from "../hooks/usePagedList";
import { ListSearch, MoreResults } from "../components/ListSearch";
import { Dialog, DialogContent, DialogTitle, DialogDescription, DialogFooter } from "../components/ui/dialog";
import { createUser, createUserInvitation, listUserInvitations, resetUserPassword, resetUserSecondFactor, resendUserInvitation, revokeUserInvitation, updateUser } from "../api/endpoints";
import { api, ApiError, getLastErrorRequestId } from "../api/client";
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

function CreateUserForm({ onSuccess }: { onSuccess: () => void }) {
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
      onSuccess();
    } catch (err: unknown) {
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setCreating(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="card" style={{ marginBottom: "1rem" }}>
      <h3>Neuen Benutzer anlegen</h3>
      {error && <p role="alert" className="error-text">{error}</p>}
      <fieldset disabled={creating} className="m-0 min-w-0 border-0 p-0">
        <div className="select-caption-grid form-grid">
          <label className="min-w-0">E-Mail *
            <input className="min-w-0 w-full" type="email" placeholder="E-Mail *" value={email} onChange={e => setEmail(e.target.value)} required />
          </label>
          <label className="min-w-0">Name
            <input className="min-w-0 w-full" type="text" placeholder="Name" value={displayName} onChange={e => setDisplayName(e.target.value)} />
          </label>
          <label className="min-w-0">Startpasswort *
            <input className="min-w-0 w-full" type="password" autoComplete="new-password" minLength={12} maxLength={128} placeholder="Startpasswort *" value={password} onChange={e => setPassword(e.target.value)} required />
          </label>
          <label className="min-w-0">Rolle
            <Select className="min-w-0 w-full" value={role} onChange={e => setRole(e.target.value)}>
              {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
          </label>
          <div className="form-actions">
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
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setInviting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="card" style={{ marginBottom: "1rem" }}>
      <h3>Benutzer einladen</h3>
      {error && <p role="alert" className="error-text">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      <p>Der Nutzer erhält eine E-Mail mit einem Link, über den er sein Passwort festlegt. Der Link ist 72 Stunden gültig.</p>
      <fieldset disabled={inviting} className="m-0 min-w-0 border-0 p-0">
        <div className="select-caption-grid form-grid">
          <label className="min-w-0">E-Mail *
            <input className="min-w-0 w-full" type="email" placeholder="E-Mail *" value={email} onChange={e => setEmail(e.target.value)} required />
          </label>
          <label className="min-w-0">Rolle
            <Select className="min-w-0 w-full" value={role} onChange={e => setRole(e.target.value)}>
              {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </Select>
          </label>
          <div className="form-actions">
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
  const [invitations, setInvitations] = React.useState<UserInvitation[]>([]);
  const [error, setError] = React.useState("");
  const [notice, setNotice] = React.useState("");
  const { mountedRef, busyRef } = useMutationGuard();

  const reload = React.useCallback(async () => {
    try {
      setInvitations(await listUserInvitations());
    } catch {
      setInvitations([]);
    }
  }, []);
  React.useEffect(() => { void reload(); }, [reload, reloadToken]);

  async function resend(invitation: UserInvitation) {
    if (busyRef.current || !mountedRef.current) return;
    busyRef.current = true; setError(""); setNotice("");
    try {
      await resendUserInvitation(invitation.id);
      if (!mountedRef.current) return;
      setNotice(`Einladung an ${invitation.email} erneut gesendet.`);
      await reload();
    } catch (err: unknown) {
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
    }
  }

  async function revoke(invitation: UserInvitation) {
    if (busyRef.current || !mountedRef.current) return;
    busyRef.current = true; setError(""); setNotice("");
    try {
      await revokeUserInvitation(invitation.id);
      if (!mountedRef.current) return;
      setNotice(`Einladung an ${invitation.email} widerrufen.`);
      await reload();
    } catch (err: unknown) {
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
    }
  }

  return <div className="card" style={{ marginBottom: "1rem" }}>
    <h3>Offene Einladungen</h3>
    {error && <p role="alert" className="error-text">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {invitations.length === 0 ? <p>Keine offenen Einladungen.</p> : <table className="data-table">
      <thead><tr><th>E-Mail</th><th>Rolle</th><th>Link gültig bis</th><th>Aktion</th></tr></thead>
      <tbody>{invitations.map(invitation => <tr key={invitation.id}>
        <td>{invitation.email}</td>
        <td>{roles.find(option => option.value === invitation.role)?.label ?? invitation.role}</td>
        <td>{formatDateTime(invitation.expires_at)}</td>
        <td><div className="actions">
          <button type="button" onClick={() => void resend(invitation)}>Erneut senden</button>
            <button type="button" onClick={() => void revoke(invitation)}>Widerrufen</button>
        </div></td>
      </tr>)}</tbody>
    </table>}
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
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open) close(); }}>
    <DialogContent onEscapeKeyDown={event => { if (busyRef.current) event.preventDefault(); }} onInteractOutside={event => { if (busyRef.current) event.preventDefault(); }}>
      <DialogTitle>{title}</DialogTitle>
      <DialogDescription>{user.display_name || "Ohne Namen"} · {user.email}</DialogDescription>
      <form onSubmit={submit}>
        {error && <p role="alert" className="error-text">{error}</p>}
        <fieldset disabled={saving} style={{ border: 0, padding: 0 }}>
          {mode === "edit" ? <>
            <div className="flex flex-wrap items-end gap-2 md:items-center">
              <div className="min-w-0 max-w-full">
                <label className="select-caption-row">Rolle<Select value={role} disabled={self} onChange={event => {
                  const value = event.target.value;
                  if (isUserRole(value)) setRole(value);
                }}>
                  {!initialRole && <option value="" disabled>Keine bekannte Rolle</option>}
                  {roles.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
                </Select></label>
              </div>
              <label><input type="checkbox" checked={active} disabled={self} onChange={event => { setActive(event.target.checked); setConfirmed(false); }} />Aktiv</label>
            </div>
            {self && <p>Die eigene Admin-Rolle und der eigene Aktivstatus können hier nicht geändert werden. Der Server verhindert Selbstherabstufung und Selbstdeaktivierung (409).</p>}
            {deactivating && !self && <label><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />Deaktivierung bestätigen: {user.email} verliert den Zugang.</label>}
          </> : <>
            <label>Neues Passwort<input type="password" autoComplete="new-password" value={password} minLength={12} maxLength={128} required onChange={event => setPassword(event.target.value)} /></label>
            <p>12 bis 128 Zeichen. Das Passwort wird nicht angezeigt oder automatisch zugestellt.</p>
            {self && <p>Das Zurücksetzen des eigenen Passworts beendet die aktuelle Sitzung. Danach ist eine erneute Anmeldung erforderlich.</p>}
          </>}
          <div className="actions">
            <button type="submit" disabled={saving || !valid}>{mode === "edit" ? "Änderungen speichern" : "Passwort zurücksetzen"}</button>
            <button type="button" disabled={saving} onClick={close}>Abbrechen</button>
          </div>
        </fieldset>
      </form>
    </DialogContent>
  </Dialog>;
}

// Confirmation of the audited second-factor reset: the kit dialog with a named
// consequence, like the delete confirmation (issue #208).
function ResetSecondFactorDialog({ user, onClose, onReset }: {
  user: User; onClose: () => void; onReset: (user: User) => void;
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
      if (mountedRef.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setSaving(false);
    }
  }

  return <Dialog open onOpenChange={open => { if (!open) close(); }}>
    <DialogContent onEscapeKeyDown={event => { if (busyRef.current) event.preventDefault(); }} onInteractOutside={event => { if (busyRef.current) event.preventDefault(); }}>
      <DialogTitle>Zweiten Faktor zurücksetzen</DialogTitle>
      <DialogDescription>
        Der zweite Faktor von {user.display_name || user.email} wird entfernt, die bisherigen Wiederherstellungscodes verfallen.
        Bei der nächsten Anmeldung richtet die Person den Faktor neu ein. Im gehosteten Angebot enden ihre bestehenden Sitzungen sofort.
        Die Aktion wird im Prüfprotokoll festgehalten.
        {!user.is_active && <span className="mt-2 block">Das Konto von {user.display_name || user.email} ist deaktiviert: Die Person kann sich erst nach einer Reaktivierung wieder anmelden und den zweiten Faktor dann neu einrichten.</span>}
      </DialogDescription>
      {error && <p role="alert" className="error-text">{error}</p>}
      <DialogFooter>
        <Button variant="outline" disabled={saving} onClick={close}>Abbrechen</Button>
        <Button disabled={saving} onClick={() => void confirm()}>{saving ? "Wird zurückgesetzt …" : "Zweiten Faktor zurücksetzen"}</Button>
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
    <DialogContent className="max-h-[90vh] overflow-y-auto">
      <DialogTitle>Problem melden</DialogTitle>
      <DialogDescription>
        Das Paket enthält Version, Systeminformationen, Konfigurationsschlüssel mit Typ oder Länge,
        Funktionsschalter, sichtbare Datenbank-Zählwerte und technische Fehlerangaben mit Request-IDs.
        Namen, E-Mails, Adressen, Zugangsdaten, Konfigurationswerte und Anfrageinhalte sind ausgeschlossen.
      </DialogDescription>
      <p className="text-sm">Es wird nichts automatisch gesendet. Prüfen Sie das Paket und hängen Sie es Ihrer Meldung im Issue-Tracker oder einer E-Mail manuell an. Beschreiben Sie Ihre Schritte sowie das erwartete und tatsächliche Verhalten.</p>
      <p className="text-sm text-muted-foreground">Die Fehlerangaben stammen aus den laufenden API-Prozessen dieses Servers und Ihrer Organisation. Nach dem Neustart eines API-Prozesses können dessen Fehlerangaben fehlen. Containerzustände sind nur im Paket des Installers enthalten.</p>
      {requestId && <p className="break-all text-sm">Letzter Fehler – Request-ID: <code>{requestId}</code></p>}
      {supportUrl && <a className="text-sm text-primary underline" href={supportUrl} target="_blank" rel="noreferrer">Problem im Issue-Tracker melden</a>}
      {linkError && <p role="alert" className="text-sm text-destructive">{linkError}</p>}
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {downloaded && <p role="status" className="text-sm">Der Download wurde gestartet. Senden Sie das Paket bei Bedarf manuell.</p>}
      <Button disabled={busy} onClick={() => void download()}>{busy ? "Diagnosepaket wird erstellt…" : "Diagnosepaket herunterladen"}</Button>
    </DialogContent>
  </Dialog>;
}

function UserAdministration({ actorId }: { actorId: string }) {
  const page = usePagedList<User>("/api/users/page");
  const [action, setAction] = React.useState<UserAction | null>(null);
  const [notice, setNotice] = React.useState("");
  return <>
    <div className="mb-4"><ProblemReport /></div>
    <InvitationSection />
    <CreateUserForm onSuccess={page.reload} />
    <ListSearch label="Benutzer suchen" onSearch={page.setQuery} />
    {page.error && <p className="error-text">{page.error}</p>}
    {notice && <p role="status">{notice}</p>}
    {page.loading && page.items.length === 0 ? <p>Lade…</p> : <div className="card paged-table">
      <table className="data-table action-table"><thead><tr><th>Name</th><th>E-Mail</th><th>Rolle</th><th>Status</th><th>Aktion</th></tr></thead>
        <tbody>{page.items.map(user => <tr key={user.id}>
          <td data-label="Name">{user.display_name || "—"}</td><td data-label="E-Mail">{user.email}</td>
          <td data-label="Rolle">{roles.find(option => option.value === user.role)?.label ?? user.role ?? "—"}</td>
          <td data-label="Status">{user.is_active ? "Aktiv" : "Deaktiviert"}</td>
          <td><div className="actions">
            <button type="button" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "edit" }); }}>Benutzer bearbeiten</button>
              <button type="button" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "reset" }); }}>Passwort zurücksetzen</button>
              <button type="button" disabled={!!action} onClick={() => { setNotice(""); setAction({ user, mode: "reset-second-factor" }); }}>Zweiten Faktor zurücksetzen</button>
          </div></td>
        </tr>)}</tbody>
      </table>
      {page.items.length === 0 && <p>Keine Benutzer gefunden.</p>}
    </div>}
    <MoreResults available={!!page.nextCursor} loading={page.loading} onMore={() => void page.loadMore()} />
    {action?.mode === "reset-second-factor"
      ? <ResetSecondFactorDialog user={action.user} onClose={() => setAction(null)}
          onReset={user => setNotice(`Der zweite Faktor von ${user.display_name || user.email} wurde zurückgesetzt. ${user.is_active
            ? "Die Person richtet ihn bei der nächsten Anmeldung neu ein."
            : "Das Konto ist deaktiviert; die Person richtet ihn nach einer Reaktivierung bei der nächsten Anmeldung neu ein."}`)} />
      : action && <UserActionDialog action={action} actorId={actorId} onClose={() => setAction(null)} onSuccess={page.reload} />}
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

  return <div className="paged-list"><h1>Benutzer</h1>{session?.role === "OWNER_ADMIN"
    ? <React.Fragment key={`${session.organization_id}:${session.user_id}:${session.role}`}><OrganizationDataCard /><p className="mb-4"><Link to="/berechtigungen">Berechtigungen verwalten</Link></p><UserAdministration actorId={session.user_id} /></React.Fragment> : <p className="error-text">Zugriff nur für Inhaber/Admin.</p>}</div>;
}
