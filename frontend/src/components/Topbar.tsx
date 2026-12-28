/**
 * Top bar (UI-Kit) -- hamburger (mobile), spacer, role chip + logout.
 */

import { Menu, LogOut, Key, Settings } from "lucide-react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { Button } from "./ui/button";
import { useState, type Ref } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "./ui/dialog";
import { Input } from "./ui/input";
import { MeldungenLink } from "./meldungen/MeldungenLink";
import { Label } from "./ui/label";
import { Notice } from "./ui/notice";
import { changePassword } from "../api/endpoints";
import { ApiError } from "../api/client";
import { roleLabel } from "../lib/roles";

interface Props {
  onToggleSidebar: () => void;
  navigationOpen?: boolean;
  navigationButtonRef?: Ref<HTMLButtonElement>;
}

export function Topbar({ onToggleSidebar, navigationOpen = false, navigationButtonRef }: Props) {
  const { session, logout } = useAuth();
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [oldPassword, setOldPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [success, setSuccess] = useState(false);
  const [mismatch, setMismatch] = useState(false);

  const handlePasswordChange = async () => {
    setError(null);
    setSuccess(false);
    setMismatch(false);

    if (newPassword !== confirmPassword) {
      setError("Neue Passwörter stimmen nicht überein.");
      setMismatch(true);
      return;
    }

    setLoading(true);
    try {
      await changePassword({
        old_password: oldPassword,
        new_password: newPassword,
      });
      setSuccess(true);
      setTimeout(() => {
        setPasswordDialogOpen(false);
        setOldPassword("");
        setNewPassword("");
        setConfirmPassword("");
        setSuccess(false);
        logout();
      }, 1500);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        setError("Altes Passwort ist falsch.");
      } else if (err instanceof ApiError && err.status === 422) {
        setError("Neues Passwort erfüllt die Anforderungen nicht.");
      } else {
        setError("Passwort konnte nicht geändert werden. Bitte erneut versuchen.");
      }
    } finally {
      setLoading(false);
    }
  };

  const resetDialog = () => {
    setOldPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setError(null);
    setSuccess(false);
    setMismatch(false);
    setPasswordDialogOpen(false);
  };

  return (
    <header className="app-topbar">
      <button
        ref={navigationButtonRef}
        className="app-menu-button"
        onClick={onToggleSidebar}
        aria-label="Navigation umschalten"
        aria-expanded={navigationOpen}
        aria-controls="mobile-navigation"
      >
        <Menu className="h-5 w-5" />
      </button>

      <Link to="/" className="topbar-brand">Verwalino</Link>

      {session && (
        <div className="actions topbar-actions">
          <span className="badge topbar-role">
            {roleLabel(session.role)}
          </span>
          <MeldungenLink />
          <Link to="/einstellungen" className="topbar-settings" aria-label="Einstellungen"><Settings aria-hidden="true" /><span>Einstellungen</span></Link>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setPasswordDialogOpen(true)}
            title="Passwort ändern"
            aria-label="Passwort ändern"
          >
            <Key className="h-4 w-4" />
            <span>Passwort ändern</span>
          </Button>
          <Button variant="ghost" size="sm" aria-label="Abmelden" onClick={logout}>
            <LogOut className="h-4 w-4" />
            <span>Abmelden</span>
          </Button>
        </div>
      )}

      <Dialog open={passwordDialogOpen} onOpenChange={(open) => {
        if (!open) resetDialog();
        else setPasswordDialogOpen(true);
      }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Passwort ändern</DialogTitle>
            <DialogDescription>
              Geben Sie Ihr aktuelles Passwort und das neue Passwort ein.
            </DialogDescription>
          </DialogHeader>

          <div className="grid gap-4">
            <div className="grid gap-[6px]">
              <Label htmlFor="old-password">Aktuelles Passwort</Label>
              <Input
                id="old-password"
                type="password"
                value={oldPassword}
                onChange={(e) => setOldPassword(e.target.value)}
                autoComplete="current-password"
              />
            </div>
            <div className="grid gap-[6px]">
              <Label htmlFor="new-password">Neues Passwort</Label>
              <Input
                id="new-password"
                type="password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                autoComplete="new-password"
              />
            </div>
            <div className="grid gap-[6px]">
              <Label htmlFor="confirm-password">Neues Passwort bestätigen</Label>
              <Input
                id="confirm-password"
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                autoComplete="new-password"
                aria-invalid={mismatch || undefined}
                aria-describedby={mismatch ? "password-refusal" : undefined}
              />
            </div>
          </div>

          {error ? <Notice tone="error" id="password-refusal" inView>{error}</Notice> : null}

          {success ? <Notice tone="success">Passwort erfolgreich geändert. Sie werden abgemeldet.</Notice> : null}

          <DialogFooter>
            <Button onClick={handlePasswordChange} disabled={loading}>
              {loading ? "Speichern…" : "Passwort ändern"}
            </Button>
            <Button variant="outline" onClick={resetDialog}>
              Abbrechen
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </header>
  );
}
