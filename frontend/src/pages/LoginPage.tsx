/**
 * Login page -- two steps when a second factor is enrolled (issue #208):
 * password first, then the code from the authenticator app or a recovery code.
 */

import { type FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { refusalMessage } from "../api/client";
import { PublicAuthLayout, PublicAuthMessage } from "../components/PublicAuthLayout";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";
import { Notice } from "../components/ui/notice";

// The sentence of the server's own refusal, shown for a failure that cannot be named.
const LOGIN_FAILED = "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.";

export function LoginPage({ signupEnabled = false, mailAvailable = false }: { signupEnabled?: boolean; mailAvailable?: boolean }) {
  const { login, completeSecondFactor, reloadSession, sessionEnded } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [pendingToken, setPendingToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [recoveryCode, setRecoveryCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [recoveryCodesRemaining, setRecoveryCodesRemaining] = useState<number | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const answer = await login(email, password);
      if (answer.second_factor_required) {
        setPendingToken(answer.pending_token ?? null);
        setCode("");
        setRecoveryCode("");
        setUseRecovery(false);
        setRecoveryCodesRemaining(null);
      }
    } catch (err) {
      setError(refusalMessage(err, LOGIN_FAILED));
    } finally {
      setLoading(false);
    }
  }

  async function handleSecondFactor(e: FormEvent) {
    e.preventDefault();
    if (!pendingToken) return;
    setError(null);
    setLoading(true);
    try {
      const answer = await completeSecondFactor(
        useRecovery ? { pending_token: pendingToken, recovery_code: recoveryCode } : { pending_token: pendingToken, code: code }
      );
      setRecoveryCodesRemaining(answer.recovery_codes_remaining ?? null);
    } catch (err) {
      // A wrong code or recovery code is refused exactly like a wrong password.
      setError(refusalMessage(err, LOGIN_FAILED));
    } finally {
      setLoading(false);
    }
  }

  function backToPassword() {
    setPendingToken(null);
    setPassword("");
    setCode("");
    setRecoveryCode("");
    setUseRecovery(false);
    setError(null);
  }

  if (pendingToken && recoveryCodesRemaining !== null) {
    // The recovery-code sign-in succeeded; the session is loaded only after "Weiter".
    const receipt = recoveryCodesRemaining === 1
      ? "Angemeldet. Es verbleibt 1 Wiederherstellungscode."
      : `Angemeldet. Es verbleiben ${recoveryCodesRemaining} Wiederherstellungscodes.`;
    return (
      <PublicAuthLayout title="Angemeldet" description={`Für ${email} wurde ein Wiederherstellungscode verwendet.`}>
        <PublicAuthMessage id="login-recovery-remaining" role="status">{receipt}</PublicAuthMessage>
        <Button type="button" size="lg" className="w-full" onClick={() => void reloadSession()}>Weiter</Button>
      </PublicAuthLayout>
    );
  }

  if (pendingToken) {
    return (
      <PublicAuthLayout title={useRecovery ? "Wiederherstellungscode eingeben" : "Code aus der Authenticator-App"} description={`Für ${email} ist ein zweiter Faktor eingerichtet.`}>
        <form onSubmit={handleSecondFactor} aria-labelledby="public-auth-title" aria-busy={loading} aria-describedby={error ? "login-error" : undefined}>
          {error && <PublicAuthMessage id="login-error">{error}</PublicAuthMessage>}
          <fieldset disabled={loading} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
            {!useRecovery ? (
              <div className="grid gap-2 [&>*]:!my-0">
                <div className="public-auth-field">
                  <Label htmlFor="login-second-factor-code">6-stelliger Code</Label>
                  <Input id="login-second-factor-code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]*" maxLength={6} value={code} onChange={(event) => setCode(event.target.value)} required autoFocus />
                </div>
                <p className="text-sm text-muted-foreground">Öffnen Sie Ihre Authenticator-App und geben Sie den aktuellen Code für verwalino ein.</p>
              </div>
            ) : (
              <div className="public-auth-field">
                <Label htmlFor="login-recovery-code">Wiederherstellungscode</Label>
                <Input id="login-recovery-code" autoComplete="off" value={recoveryCode} onChange={(event) => setRecoveryCode(event.target.value)} required autoFocus />
              </div>
            )}
            <div className="actions">
              <button type="button" className="link public-auth-recovery" onClick={() => { setUseRecovery(value => !value); setError(null); }}>
                {useRecovery ? "Zum Authenticator-Code" : "Authenticator-App nicht zur Hand?"}
              </button>
              <Button type="submit" size="lg" className="w-full" disabled={loading}>
                {loading ? "Anmeldung läuft …" : "Anmelden"}
              </Button>
            </div>
          </fieldset>
        </form>
        {/* Only an account that has a factor and whose password was accepted reaches this step. */}
        <p className="public-auth-note">Weder Authenticator-App noch Wiederherstellungscodes mehr? Bitten Sie eine Person mit Admin-Rechten in Ihrer Organisation, den zweiten Faktor zurückzusetzen. Gibt es niemanden, wenden Sie sich an den Betreiber dieser verwalino-Installation.</p>
        <p className="public-auth-footer"><button type="button" className="link" disabled={loading} onClick={backToPassword}>Zurück zur Anmeldung</button></p>
      </PublicAuthLayout>
    );
  }

  return (
    <PublicAuthLayout title="Anmelden" description="Melden Sie sich mit Ihrem Benutzerkonto an.">
      {sessionEnded && <Notice tone="info" live>Ihre Sitzung wurde beendet, zum Beispiel weil Ihr Zugang zurückgesetzt wurde oder die Sitzung abgelaufen ist. Bitte melden Sie sich erneut an.</Notice>}
      <form onSubmit={handleSubmit} aria-labelledby="public-auth-title" aria-busy={loading} aria-describedby={error ? "login-error" : undefined}>
        {error && <PublicAuthMessage id="login-error">{error}</PublicAuthMessage>}
        <fieldset disabled={loading} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          <div className="public-auth-field">
            <Label htmlFor="login-email">E-Mail</Label>
            <Input id="login-email" type="email" value={email} onChange={(event) => setEmail(event.target.value)} required autoComplete="email" autoFocus />
          </div>
          <div className="public-auth-field">
            <Label htmlFor="login-password">Passwort</Label>
            <Input id="login-password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} required autoComplete="current-password" />
          </div>
          {mailAvailable && <Link className="link public-auth-recovery" to="/passwort-vergessen">Passwort vergessen?</Link>}
          <Button type="submit" size="lg" className="w-full" disabled={loading}>
            {loading ? "Anmeldung läuft …" : "Anmelden"}
          </Button>
        </fieldset>
      </form>
      {signupEnabled && <p className="public-auth-footer"><Link className="link" to="/signup">Konto erstellen</Link></p>}
    </PublicAuthLayout>
  );
}
