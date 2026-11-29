/**
 * Root application component.
 *
 * - Wraps everything in AuthProvider.
 * - Routes an unclaimed installation to token-gated browser setup.
 * - If not authenticated, shows the Login page.
 * - If authenticated, shows the AppShell with routed content.
 */

import { BrowserRouter, Routes, Route, Navigate, useLocation, useParams } from "react-router-dom";
import { AuthProvider } from "./auth/AuthContext";
import { DesignThemeProvider } from "./design/DesignThemeContext";
import { SettingsPage } from "./pages/SettingsPage";
import { useAuth } from "./auth/useAuth";
import { AppShell } from "./components/AppShell";
import { LoginPage } from "./pages/LoginPage";
import { SecondFactorEnrolmentPage } from "./pages/SecondFactorEnrolmentPage";
import { PasswordResetRequestPage } from "./pages/PasswordResetRequestPage";
import { PasswordResetPage } from "./pages/PasswordResetPage";
import { InvitationAcceptPage } from "./pages/InvitationAcceptPage";
import { SignupPage, SignupConfirmPage } from "./pages/SignupPage";
import { SetupPage } from "./pages/SetupPage";
import { useDeploymentMode } from "./auth/useDeploymentMode";
import { useSetupStatus } from "./auth/useSetupStatus";
import { TasksPage } from "./pages/TasksPage";
import { LettersPage } from "./pages/LettersPage";
import { DashboardPage } from "./pages/DashboardPage";
import { MandatePage } from "./pages/MandatePage";
import { DunningQuarantinePage } from "./pages/DunningQuarantinePage";
import { MandateQuarantinePage } from "./pages/MandateQuarantinePage";
import { AccessPreparationPage } from "./pages/AccessPreparationPage";
import { SourceClassificationsPage } from "./pages/SourceClassificationsPage";
import { SourceAdmissionReviewsPage } from "./pages/SourceAdmissionReviewsPage";
import { PersonDataDomainsPage } from "./pages/PersonDataDomainsPage";
import { PropertyDataDomainsPage } from "./pages/PropertyDataDomainsPage";
import { AccountingScopesPage } from "./pages/AccountingScopesPage";
import { VisualDisclosuresPage } from "./pages/VisualDisclosuresPage";
import { UsersPage } from "./pages/UsersPage";
import { PropertiesPage } from "./pages/PropertiesPage";
import { PropertyDetailPage } from "./pages/PropertyDetailPage";
import { UnitDetailPage } from "./pages/UnitDetailPage";
import { PersonsPage } from "./pages/PersonsPage";
import { PersonDetailPage } from "./pages/PersonDetailPage";
import { CostEntriesPage } from "./pages/CostEntriesPage";
import { CostEntryDetailPage } from "./pages/CostEntryDetailPage";
import { InboxPage } from "./pages/InboxPage";
import { IntakeBatchPage } from "./pages/IntakeBatchPage";
import { ExceptionsPage } from "./pages/ExceptionsPage";
import { ExceptionDetailPage } from "./pages/ExceptionDetailPage";
import { IntakeSourcePage } from "./pages/IntakeSourcePage";
import { ContextMappingPage } from "./pages/ContextMappingPage";
import { InvoiceDocumentsPage } from "./pages/InvoiceDocumentsPage";
import { InvoiceDocumentDetailPage } from "./pages/InvoiceDocumentDetailPage";
import { SettlementsPage } from "./pages/SettlementsPage";
import { SettlementDetailPage } from "./pages/SettlementDetailPage";
import SpecialLeviesPage from "./pages/SpecialLeviesPage";
import { EconomicPlansPage } from "./pages/EconomicPlansPage";
import { EconomicPlanDetailPage } from "./pages/EconomicPlanDetailPage";
import { WegSettlementsPage } from "./pages/WegSettlementsPage";
import { WegSettlementDetailPage } from "./pages/WegSettlementDetailPage";
import { AssetReportsPage } from "./pages/AssetReportsPage";
import { AssetReportDetailPage } from "./pages/AssetReportDetailPage";
import { BankAccountsPage } from "./pages/BankAccountsPage";
import { BankTransactionsPage } from "./pages/BankTransactionsPage";
import { PaymentsPage } from "./pages/PaymentsPage";
import { DepositsPage } from "./pages/DepositsPage";
import { PaymentDetailPage } from "./pages/PaymentDetailPage";
import { MietkontoPage } from "./pages/MietkontoPage";
import { ReportsPage } from "./pages/ReportsPage";
import { OpenItemsPage } from "./pages/OpenItemsPage";
import { DunningNoticesPage } from "./pages/DunningNoticesPage";
import { DunningNoticeDetailPage } from "./pages/DunningNoticeDetailPage";
import { MeetingsPage } from "./pages/MeetingsPage";
import { MeetingDetailPage } from "./pages/MeetingDetailPage";
import { ResolutionRegisterPage } from "./pages/ResolutionRegisterPage";
import { FristenmonitorPage } from "./pages/FristenmonitorPage";
import { MandateDetailPage } from "./pages/MandateDetailPage";
import { DeclarationImportPage } from "./pages/DeclarationImportPage";
import { DeclarationReviewPage } from "./pages/DeclarationReviewPage";
import { MeldungenPage } from "./pages/MeldungenPage";
import { PropertyKnowledgePage } from "./pages/PropertyKnowledgePage";

import { PermissionsLayout, PermissionsOverview, PermissionsReviews } from "./pages/PermissionsPage";

function PermissionRedirect({ to, parameter }: { to: string; parameter: "scopeId" | "reviewId" }) {
  const params = useParams();
  return <Navigate to={`${to}/${encodeURIComponent(params[parameter] ?? "")}`} replace />;
}

function PublicAuthRoutes() {
  const deployment = useDeploymentMode();
  const location = useLocation();

  // The enrolment wizard exists only for a restricted session; without one (after
  // "Abmelden" or an ended session) the address returns to the sign-in at "/".
  if (location.pathname === "/zweiter-faktor") return <Navigate to="/" replace />;

  if (deployment.mode === null && !deployment.error) return <main className="p-6" role="status">Lade...</main>;

  if (location.pathname === "/signup" || location.pathname === "/signup/confirm") {
    if (deployment.mode !== "hosted") return <Navigate to="/login" replace />;
    return location.pathname === "/signup/confirm" ? <SignupConfirmPage /> : <SignupPage />;
  }

  if (location.pathname === "/passwort-vergessen") return <PasswordResetRequestPage />;
  if (location.pathname === "/passwort-zuruecksetzen") return <PasswordResetPage />;
  if (location.pathname === "/einladung") return <InvitationAcceptPage />;

  return <LoginPage signupEnabled={deployment.mode === "hosted"} mailAvailable={deployment.mailAvailable} />;
}

export function AppRoutes() {
  const { loading, session } = useAuth();
  const setup = useSetupStatus();
  const location = useLocation();

  const setupRequired = !setup.error ? setup.required : false;

  if (loading || setupRequired === null) {
    return (
      <div style={{ padding: "2rem", textAlign: "center" }}>Lade...</div>
    );
  }

  if (setupRequired) {
    return <Routes>
      <Route path="/setup" element={<SetupPage onClosed={setup.markClosed} />} />
      <Route path="*" element={<Navigate to="/setup" replace />} />
    </Routes>;
  }

  if (location.pathname === "/setup") return <Navigate to="/login" replace />;

  if (
    !session ||
    location.pathname === "/signup" ||
    location.pathname === "/signup/confirm" ||
    location.pathname === "/passwort-vergessen" ||
    location.pathname === "/passwort-zuruecksetzen" ||
    location.pathname === "/einladung"
  ) {
    return <PublicAuthRoutes />;
  }

  // Issue #208 (hosted): a restricted session reaches only the enrolment
  // wizard until the second factor is confirmed.
  if (session.second_factor_enrolment_required) {
    return <Routes>
      <Route path="/zweiter-faktor" element={<SecondFactorEnrolmentPage />} />
      <Route path="*" element={<Navigate to="/zweiter-faktor" replace />} />
    </Routes>;
  }

  const canWriteDeclarations = session.role === "OWNER_ADMIN" || session.role === "CLERK";

  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<DashboardPage />} />
        <Route path="/einstellungen" element={<SettingsPage />} />
        <Route path="/meldungen" element={<MeldungenPage />} />
        <Route path="/aufgaben" element={<TasksPage />} />
        <Route path="/briefe" element={<LettersPage />} />
        <Route path="/mandate" element={<MandatePage />} />
        <Route path="/mandate/:mandateId" element={<MandateDetailPage />} />
        <Route path="/objekte" element={<PropertiesPage />} />
        <Route path="/teilungserklaerung/import" element={canWriteDeclarations ? <DeclarationImportPage /> : <Navigate to="/objekte" replace />} />
        <Route path="/teilungserklaerung/import/:importId" element={canWriteDeclarations ? <DeclarationImportPage /> : <Navigate to="/objekte" replace />} />
        <Route path="/teilungserklaerung/import/:importId/review" element={canWriteDeclarations ? <DeclarationReviewPage /> : <Navigate to="/objekte" replace />} />
        <Route path="/objekte/:propertyId" element={<PropertyDetailPage />} />
        <Route path="/objekte/:propertyId/wissen" element={<PropertyKnowledgePage />} />
        <Route path="/objekte/:propertyId/teilungserklaerung/import" element={canWriteDeclarations ? <DeclarationImportPage /> : <Navigate to="/objekte" replace />} />
        <Route path="/objekte/:propertyId/einheiten/:unitId" element={<UnitDetailPage />} />
        <Route path="/personen" element={<PersonsPage />} />
        <Route path="/personen/:personId" element={<PersonDetailPage />} />
        <Route path="/kosten" element={<CostEntriesPage />} />
        <Route path="/kosten/:entryId" element={<CostEntryDetailPage />} />
        <Route path="/klaerungsfaelle" element={<ExceptionsPage />} />
        <Route path="/zuordnungen/:versionId" element={<ContextMappingPage />} />
        <Route path="/klaerungsfaelle/:caseId" element={<ExceptionDetailPage />} />
        <Route path="/posteingang" element={<InboxPage />} />
        <Route path="/posteingang/:batchId" element={<IntakeBatchPage />} />
        <Route path="/posteingang/belege/:documentRefId" element={<IntakeSourcePage />} />
        <Route path="/belege" element={<InvoiceDocumentsPage />} />
        <Route path="/belege/:docId" element={<InvoiceDocumentDetailPage />} />
        <Route path="/abrechnungen" element={<SettlementsPage />} />
        <Route path="/abrechnungen/:runId" element={<SettlementDetailPage />} />
        <Route path="/sonderumlagen" element={<SpecialLeviesPage />} />
        <Route path="/wirtschaftsplaene" element={<EconomicPlansPage />} />
        <Route path="/wirtschaftsplaene/:planId" element={<EconomicPlanDetailPage />} />
        <Route path="/weg-abrechnungen" element={<WegSettlementsPage />} />
        <Route path="/weg-abrechnungen/:runId" element={<WegSettlementDetailPage />} />
        <Route path="/vermoegensberichte" element={<AssetReportsPage />} />
        <Route path="/vermoegensberichte/:runId" element={<AssetReportDetailPage />} />
        <Route path="/bankkonten" element={<BankAccountsPage />} />
        <Route path="/bankkonten/:id/umsaetze" element={<BankTransactionsPage />} />
        <Route path="/zahlungen" element={<PaymentsPage />} />
        <Route path="/kautionen" element={<DepositsPage />} />
        <Route path="/zahlungen/:paymentId" element={<PaymentDetailPage />} />
        <Route path="/mietkonto" element={<MietkontoPage />} />
        <Route path="/berichte" element={<ReportsPage />} />
        <Route path="/offene-posten" element={<OpenItemsPage />} />
        <Route path="/mahnungen" element={<DunningNoticesPage />} />
        <Route path="/mahnungen/:dunningId" element={<DunningNoticeDetailPage />} />
        <Route path="/versammlungen" element={<MeetingsPage />} />
        <Route path="/versammlungen/:meetingId" element={<MeetingDetailPage />} />
        <Route path="/beschluss-sammlung" element={<ResolutionRegisterPage />} />
        <Route path="/fristen" element={<FristenmonitorPage />} />
        <Route path="/users" element={<UsersPage />} />
        <Route path="/mahnquarantaene" element={<Navigate to="/berechtigungen/pruefungen/mahnungen" replace />} />
        <Route path="/mandatsquarantaene" element={<Navigate to="/berechtigungen/pruefungen/mandate" replace />} />
        <Route path="/freigaben-vorbereiten" element={<Navigate to="/berechtigungen/bestand" replace />} />
        <Route path="/altquellen" element={<SourceClassificationsPage />} />
        <Route path="/altquellen/:reviewId" element={<SourceClassificationsPage />} />
        <Route path="/quellenfreigaben" element={<Navigate to="/berechtigungen/pruefungen/quellen" replace />} />
        <Route path="/quellenfreigaben/:reviewId" element={<PermissionRedirect to="/berechtigungen/pruefungen/quellen" parameter="reviewId" />} />
        <Route path="/kontaktdaten-rechte" element={<PersonDataDomainsPage />} />
        <Route path="/kontaktdaten-rechte/:domainId" element={<PersonDataDomainsPage />} />
        <Route path="/gebaeudedaten-rechte" element={<PropertyDataDomainsPage />} />
        <Route path="/gebaeudedaten-rechte/:domainId" element={<PropertyDataDomainsPage />} />
        <Route path="/berechtigungen" element={<PermissionsLayout />}>
          <Route index element={<PermissionsOverview />} />
          <Route path="teamrechte" element={<AccountingScopesPage />} />
          <Route path="teamrechte/:scopeId" element={<AccountingScopesPage />} />
          <Route path="bestand" element={<AccessPreparationPage />} />
          <Route path="pruefungen" element={<PermissionsReviews />} />
          <Route path="pruefungen/quellen" element={<SourceAdmissionReviewsPage />} />
          <Route path="pruefungen/quellen/:reviewId" element={<SourceAdmissionReviewsPage />} />
          <Route path="pruefungen/mahnungen" element={<DunningQuarantinePage />} />
          <Route path="pruefungen/mandate" element={<MandateQuarantinePage />} />
        </Route>
        <Route path="/seitenauszuege" element={<VisualDisclosuresPage />} />
        <Route path="/berechtigungen/:scopeId" element={<PermissionRedirect to="/berechtigungen/teamrechte" parameter="scopeId" />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <DesignThemeProvider><AppRoutes /></DesignThemeProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
