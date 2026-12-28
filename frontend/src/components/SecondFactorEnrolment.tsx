/**
 * Second-factor enrolment flow (issue #208): QR code and typed secret,
 * confirmation with one code, then the ten one-time recovery codes.
 * Shared by the settings section and the hosted enrolment wizard.
 */

import { type FormEvent, useState } from "react";
import QRCode from "qrcode";
import * as endpoints from "../api/endpoints";
import { refusalMessage } from "../api/client";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import { Notice } from "./ui/notice";

type Phase =
  | { kind: "intro" }
  | { kind: "pending"; secret: string; otpauthUri: string; qrDataUrl: string }
  | { kind: "confirmed"; recoveryCodes: string[] }
  | { kind: "done" };

export type EnrolmentPhase = Phase["kind"];

/** `onPhaseChange` lets the hosted wizard keep its heading and sign-out in step with the flow. */
export function SecondFactorEnrolment({ onDone, onPhaseChange }: { onDone?: () => void; onPhaseChange?: (phase: EnrolmentPhase) => void }) {
  const [phase, setShownPhase] = useState<Phase>({ kind: "intro" });
  // Reported with the change itself, not from an effect: an effect showed the recovery codes one commit next to "Abmelden".
  const setPhase = (next: Phase) => { setShownPhase(next); onPhaseChange?.(next.kind); };
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function start() {
    setError(null);
    setBusy(true);
    try {
      const enrolment = await endpoints.startSecondFactorEnrolment();
      const qrDataUrl = await QRCode.toDataURL(enrolment.otpauth_uri, { width: 220, margin: 1 });
      setPhase({ kind: "pending", secret: enrolment.secret, otpauthUri: enrolment.otpauth_uri, qrDataUrl });
    } catch (err) {
      setError(refusalMessage(err, "Einrichtung fehlgeschlagen"));
    } finally {
      setBusy(false);
    }
  }

  async function confirm(event: FormEvent) {
    event.preventDefault();
    if (phase.kind !== "pending") return;
    setError(null);
    setBusy(true);
    try {
      const answer = await endpoints.confirmSecondFactorEnrolment(code.replace(/\s/g, ""));
      setPhase({ kind: "confirmed", recoveryCodes: answer.recovery_codes });
    } catch (err) {
      setError(refusalMessage(err, "Bestätigung fehlgeschlagen"));
    } finally {
      setBusy(false);
    }
  }

  if (phase.kind === "confirmed") {
    return (
      <div className="second-factor-recovery grid gap-4 [&>*]:!my-0" data-testid="second-factor-recovery">
        <Notice tone="success">Der zweite Faktor ist eingerichtet. Bitte speichern Sie die zehn Wiederherstellungscodes jetzt ab — sie werden nicht erneut angezeigt.</Notice>
        <ol className="recovery-codes">
          {phase.recoveryCodes.map(item => <li key={item}><code>{item}</code></li>)}
        </ol>
        <div className="actions theme-save-row">
          <Button variant="outline" onClick={() => window.print()}>Wiederherstellungscodes drucken</Button>
          <Button onClick={() => { setPhase({ kind: "done" }); setCode(""); onDone?.(); }}>Fertig</Button>
        </div>
      </div>
    );
  }

  if (phase.kind === "done") {
    return <p role="status">Der zweite Faktor ist eingerichtet.</p>;
  }

  if (phase.kind === "pending") {
    return (
      <form onSubmit={confirm} aria-busy={busy} className="grid gap-4 [&>*]:!my-0">
        <p>Scannen Sie den QR-Code mit Ihrer Authenticator-App, oder geben Sie den Schlüssel manuell ein. Bestätigen Sie danach mit dem aktuellen 6-stelligen Code.</p>
        <div className="second-factor-enrolment">
          <img src={phase.qrDataUrl} width={220} height={220} alt="QR-Code für die Authenticator-App" />
          <div className="grid gap-2 [&>*]:!my-0">
            <p className="section-label">Schlüssel manuell eingeben</p>
            {/* In groups of four, as it is typed; the line breaks between the groups only. */}
            <p><code className="second-factor-secret !break-normal">{phase.secret.match(/.{1,4}/g)!.join(" ")}</code></p>
          </div>
        </div>
        <fieldset disabled={busy} className="m-0 grid min-w-0 gap-4 border-0 p-0 [&>*]:!my-0">
          <div className="select-caption-stack">
            <Label htmlFor="second-factor-confirm-code">Aktueller 6-stelliger Code</Label>
            <Input id="second-factor-confirm-code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]*" maxLength={6} value={code} onChange={(event) => setCode(event.target.value)} required autoFocus aria-invalid={error ? true : undefined} aria-describedby={error ? "second-factor-refusal" : undefined} />
          </div>
          {error && <Notice tone="error" id="second-factor-refusal" inView>{error}</Notice>}
          <div className="actions"><Button type="submit" disabled={busy}>{busy ? "Wird geprüft …" : "Zweiten Faktor bestätigen"}</Button></div>
        </fieldset>
      </form>
    );
  }

  return (
    <div className="grid gap-4 [&>*]:!my-0">
      <p>Schützt Ihr Benutzerkonto mit einem Code aus einer Authenticator-App zusätzlich zum Passwort.</p>
      {error && <Notice tone="error" inView>{error}</Notice>}
      <div className="actions"><Button onClick={() => void start()} disabled={busy}>{busy ? "Wird vorbereitet …" : "Zweiten Faktor einrichten"}</Button></div>
    </div>
  );
}

