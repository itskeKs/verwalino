import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError, refusalMessage } from "../api/client";
import { PasswordRecoveryCard } from "../components/PasswordRecoveryCard";
import { PublicAuthMessage } from "../components/PublicAuthLayout";
import { Button } from "../components/ui/button";
import { Input } from "../components/ui/input";
import { Label } from "../components/ui/label";

const TOKEN_KEY = "verwalino.password-reset-token";

export function PasswordResetPage() {
  const [params, setParams] = useSearchParams();
  const [token, setToken] = useState(() => params.get("token") ?? sessionStorage.getItem(TOKEN_KEY) ?? "");
  const [password, setPassword] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [complete, setComplete] = useState(false);
  // The same mismatch twice in a row is one batched state change: the count makes it a new message, which takes the focus.
  const [attempt, setAttempt] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => {
    if (params.has("token")) {
      sessionStorage.setItem(TOKEN_KEY, params.get("token") ?? "");
      setParams({}, { replace: true });
    }
  }, [params, setParams]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (inFlight.current || complete) return;
    setError(null);
    setAttempt(value => value + 1);
    if (password !== repeat) {
      setError("Die Passwörter stimmen nicht überein. Bitte prüfen Sie Ihre Eingabe.");
      return;
    }
    inFlight.current = true; setBusy(true);
    try {
      await api.post("/api/auth/password-reset/confirm", { token, password });
      sessionStorage.removeItem(TOKEN_KEY); setToken(""); setPassword(""); setRepeat("");
      setComplete(true);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 403) {
        sessionStorage.removeItem(TOKEN_KEY); setToken("");
      }
      setError(refusalMessage(failure, "Zurücksetzen derzeit nicht verfügbar. Bitte versuchen Sie es erneut."));
    } finally {
      inFlight.current = false; setBusy(false);
    }
  }
  return <PasswordRecoveryCard title="Passwort zurücksetzen" description="Wählen Sie ein neues Passwort. Anschließend melden Sie sich damit an.">
    {complete ? <>
      <PublicAuthMessage role="status">Ihr Passwort wurde geändert. Alle bisherigen Sitzungen wurden beendet.</PublicAuthMessage>
      <p className="public-auth-footer"><a className="link" href="/login">Zur Anmeldung</a></p>
    </> : <>
      <form onSubmit={submit} noValidate aria-busy={busy} aria-describedby={error ? "reset-error" : undefined}>
        {error && <PublicAuthMessage key={attempt} id="reset-error">{error}</PublicAuthMessage>}
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          <div className="grid gap-2 [&>*]:!my-0"><div className="public-auth-field"><Label htmlFor="reset-password">Neues Passwort</Label><Input id="reset-password" type="password" className="h-11" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" aria-describedby="reset-password-help" required /></div><p id="reset-password-help" className="text-sm text-muted-foreground">Verwenden Sie 12 bis 128 Zeichen.</p></div>
          <div className="public-auth-field"><Label htmlFor="reset-repeat">Passwort wiederholen</Label><Input id="reset-repeat" type="password" className="h-11" value={repeat} onChange={(e) => setRepeat(e.target.value)} autoComplete="new-password" required /></div>
          <Button type="submit" size="lg" className="w-full">{busy ? "Passwort wird gespeichert …" : "Passwort speichern"}</Button>
        </fieldset>
      </form>
      <p className="public-auth-footer"><Link className="link" to="/passwort-vergessen">Neuen Link anfordern</Link></p>
    </>}
  </PasswordRecoveryCard>;
}
