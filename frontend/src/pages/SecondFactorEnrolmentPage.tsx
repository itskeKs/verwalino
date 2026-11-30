/**
 * Hosted enrolment wizard (issue #208, owner decision of 5 Nov 2026):
 * a hosted staff account without a confirmed factor sees only this page
 * until the enrolment is complete. The backend restricts the session to
 * the second-factor routes; confirming reissues a full session cookie.
 * Heading, description and "Abmelden" follow the flow (issue #779): the
 * recovery codes are shown once, so signing out is not offered there.
 */

import { useState } from "react";
import { PublicAuthLayout } from "../components/PublicAuthLayout";
import { SecondFactorEnrolment, type EnrolmentPhase } from "../components/SecondFactorEnrolment";
import { useAuth } from "../auth/useAuth";

const SETUP = {
  title: "Zweiten Faktor einrichten",
  description: "Für Ihr Benutzerkonto ist ein zweiter Faktor vorgeschrieben. Richten Sie ihn jetzt ein, um verwalino zu nutzen.",
};

const TEXTS: Record<EnrolmentPhase, { title: string; description: string }> = {
  intro: SETUP,
  pending: SETUP,
  confirmed: {
    title: "Wiederherstellungscodes",
    description: "Mit einem dieser Codes melden Sie sich an, wenn Sie keinen Zugriff auf Ihre Authenticator-App haben. Jeder Code gilt nur einmal.",
  },
  done: {
    title: "Zweiter Faktor eingerichtet",
    description: "Die Einrichtung ist abgeschlossen. Die Anwendung wird geöffnet.",
  },
};

export function SecondFactorEnrolmentPage() {
  const { reloadSession, logout } = useAuth();
  const [phase, setPhase] = useState<EnrolmentPhase>("intro");
  const canSignOut = phase === "intro" || phase === "pending";
  return (
    <PublicAuthLayout title={TEXTS[phase].title} description={TEXTS[phase].description}>
      <SecondFactorEnrolment onDone={() => void reloadSession()} onPhaseChange={setPhase} />
      {canSignOut && <p className="public-auth-footer"><button type="button" className="link" onClick={() => void logout()}>Abmelden</button></p>}
    </PublicAuthLayout>
  );
}
