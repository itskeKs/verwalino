import { Link } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { OrganizationAiSettingsSection } from './OrganizationAiSettingsSection';
import { LegalAssentsSection } from './LegalAssentsSection';
import { SecondFactorEnrolment } from '../components/SecondFactorEnrolment';
import { useSecondFactorStatus } from '../components/useSecondFactorStatus';

export function SettingsPage() {
  const { session } = useAuth();
  // The cards hold what they read and what is typed into them; another account starts them afresh.
  return <AccountSettings key={`${session?.organization_id}:${session?.user_id}`} />;
}

function AccountSettings() {
  const { session } = useAuth();
  return <div className="grid gap-6 [&>*]:!my-0">
    <header className="grid gap-2 [&>*]:!my-0"><p className="section-label">Ihr Benutzerkonto</p><h1>Einstellungen</h1></header>
    {session?.role === "OWNER_ADMIN" && <p>
      <Link to="/users#organization-data-title" className="link inline-flex min-h-11 items-center">Organisationsdaten exportieren</Link>
    </p>}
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
