import { Check, LayoutDashboard, Building2, Inbox, House } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { useDesignTheme } from "../design/useDesignTheme";
import type { DesignTheme } from "../api/types";
import { Button } from "../components/ui/button";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { OrganizationAiSettingsSection } from './OrganizationAiSettingsSection';
import { LegalAssentsSection } from './LegalAssentsSection';
import { SecondFactorEnrolment } from '../components/SecondFactorEnrolment';
import { useSecondFactorStatus } from '../components/useSecondFactorStatus';

export function SettingsPage() {
  const { session } = useAuth();
  return <PersonalDesign key={`${session?.organization_id}:${session?.user_id}`} />;
}

function PersonalDesign() {
  const { session } = useAuth();
  const { theme, loaded, loading, saving, error, save, reload } = useDesignTheme();
  const [draft, setDraft] = useState<DesignTheme | null>(null);
  const [saved, setSaved] = useState(false);
  const selected = draft ?? theme;
  const changed = selected !== theme;
  async function submit() {
    setSaved(false);
    if (await save(selected)) { setSaved(true); setDraft(null); }
  }
  return <div className="grid gap-6 [&>*]:!my-0">
    <header className="grid gap-2 [&>*]:!my-0"><p className="section-label">Ihr Benutzerkonto</p><h1>Einstellungen</h1><p className="muted">Ihr Design. Für Ihre tägliche Arbeit.</p></header>
    {session?.role === "OWNER_ADMIN" && <p>
      <Link to="/users#organization-data-title" className="link inline-flex min-h-11 items-center">Organisationsdaten exportieren</Link>
    </p>}
    <section className="card personal-design grid gap-4 [&>*]:!my-0" aria-labelledby="design-heading">
      <div className="grid gap-2 [&>*]:!my-0">
        <h2 id="design-heading">Persönliches Design</h2>
        <p className="muted">Die Auswahl gilt nur für Ihr Benutzerkonto. Andere Personen Ihrer Organisation behalten ihr eigenes Design. Alle Funktionen bleiben verfügbar.</p>
      </div>
      {saved && <Notice tone="success" confirmation onClose={() => setSaved(false)}>Design für Ihr Benutzerkonto gespeichert.</Notice>}
      {loading && <ListState loading error={null} empty={null} />}
      {error && !loaded && <ListState loading={false} error={error} retry={reload} empty={null} />}
      <fieldset className="theme-options" disabled={!loaded || saving}>
        <legend className="sr-only">Design auswählen</legend>
        {(["klar", "warm"] as const).map(option => <label className={`theme-option theme-option--${option}`} key={option}>
          <div className="theme-mini" aria-hidden="true">
            <div className="theme-mini-nav"><House size={15} /><span>verwalino</span><LayoutDashboard size={14} /><Building2 size={14} /><Inbox size={14} /></div>
            <div className="theme-mini-work"><span className="theme-mini-title" /><div className="theme-mini-columns"><div><span /><span /></div><div><span /><span /><span /></div></div></div>
          </div>
          <div className="theme-option-caption"><input type="radio" name="design-theme" value={option} checked={selected === option} onChange={() => { setDraft(option); setSaved(false); }} /><div><strong>{option === "klar" ? "Klar" : "Warm"}</strong><p>{option === "klar" ? "Klare Struktur, blaue Akzente und seitliche Navigation." : "Ruhige Flächen, Petrol und horizontale Navigation."}</p></div>{selected === option && <Check className="text-primary" size={18} aria-hidden="true" />}</div>
        </label>)}
      </fieldset>
      <div className="theme-save-row">{error && loaded && <div className="basis-full"><Notice tone="error" inView>{error}</Notice></div>}<div className="actions"><Button onClick={() => void submit()} disabled={!loaded || !changed || saving}>{saving ? "Wird gespeichert …" : "Design speichern"}</Button></div><p role="status">{saved ? "" : changed ? "Noch nicht gespeichert." : loaded ? "Das gespeicherte Design ist aktiv." : ""}</p></div>
    </section>
    {session?.role === 'OWNER_ADMIN' && <OrganizationAiSettingsSection key={session.organization_id} organizationId={session.organization_id} />}
    {session?.role === 'OWNER_ADMIN' && <LegalAssentsSection />}
    <SecondFactorSettingsSection />
  </div>;
}

function SecondFactorSettingsSection() {
  const { enrolled, error, reload } = useSecondFactorStatus();
  return <section className="card grid min-w-0 gap-4 [&>*]:!my-0" aria-labelledby="second-factor-heading">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2 id="second-factor-heading">Zweiter Faktor</h2>
      <p className="muted">Code aus einer Authenticator-App zusätzlich zum Passwort. Ohne Telefon melden Sie sich mit einem der zehn Wiederherstellungscodes an.</p>
    </div>
    {enrolled === null && !error && <ListState loading error={null} empty={null} />}
    {error && <Notice tone="error">{error}</Notice>}
    {enrolled === false && <SecondFactorEnrolment onDone={reload} />}
    {enrolled === true && <p role="status">Der zweite Faktor ist eingerichtet. Verlorene Geräte ersetzt eine Administratorin oder ein Administrator über die Benutzerverwaltung.</p>}
  </section>;
}
