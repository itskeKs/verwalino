import { formatDateTime } from "../lib/format";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { api } from "../api/client";
import type { AccessPreparation } from "../api/types";
import { useAuth } from "../auth/useAuth";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { AdminOnlyNotice } from "../components/AdminOnlyNotice";
import { ListState } from "../components/ui/list-state";
import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { cn } from "../lib/utils";
import { sourceSecurityGuidance, sourceSecurityLabels, type SourceSecurityStatus } from "../lib/sourceSecurity";
import { SourceAdmissionReviewsPage } from "./SourceAdmissionReviewsPage";
import { DunningQuarantinePage } from "./DunningQuarantinePage";
import { MandateQuarantinePage } from "./MandateQuarantinePage";

export function PermissionsLayout() {
  const { session } = useAuth();
  return <div className="grid min-w-0 gap-6 [&>*]:!my-0">
    <header className="grid gap-4 [&>*]:!my-0">
      <div className="grid gap-2 [&>*]:!my-0">
        <h1>Berechtigungen</h1>
        {session?.role === "OWNER_ADMIN" && <p>Verwalten Sie, wer Objektdaten, Quellen und Finanzbereiche sehen und bearbeiten darf.</p>}
      </div>
      {session?.role === "OWNER_ADMIN" && <>
        <nav aria-label="Berechtigungsbereiche" className="actions">
          {[["/berechtigungen", "Übersicht"], ["/berechtigungen/teamrechte", "Teamrechte"], ["/berechtigungen/bestand", "Bestand prüfen"], ["/berechtigungen/pruefungen", "Offene Prüfungen"]].map(([to, label]) =>
            <NavLink key={to} to={to} end={to === "/berechtigungen"} className={({ isActive }) => cn("btn", isActive && "btn--primary")}>{label}</NavLink>)}
        </nav>
        <p className="flex flex-wrap gap-x-4 gap-y-2"><Link className="link" to="/kontaktdaten-rechte">Kontaktdaten-Rechte</Link><Link className="link" to="/gebaeudedaten-rechte">Gebäudedaten-Rechte</Link></p>
      </>}
    </header>
    <Outlet />
  </div>;
}

const metrics: [keyof AccessPreparation["counts"], string][] = [
  ["properties_without_domain", "Objekte ohne Datenbereich"], ["properties_without_current_reader", "Objekte ohne Lesefreigabe"],
  ["contacts_without_domain", "Kontakte ohne gemeinsamen Datenbereich"], ["contacts_without_current_reader", "Kontakte ohne berechtigten Leser"],
  ["contacts_unknown_creator", "Kontakte mit unbekanntem Ersteller"],
  ["originals_quarantined", "Gebäudeoriginale in Quarantäne"], ["bound_originals_without_review_record", "Zugeordnete Originale ohne Prüfvermerk"],
  ["unbound_originals_unknown_uploader", "Nicht zugeordnete Originale mit unbekannter Herkunft"],
  ["bank_accounts_without_scope", "Konten ohne Abrechnungskreis"], ["payments_without_scope", "Zahlungen ohne Abrechnungskreis"],
  ["cost_entries_without_scope", "Kosten ohne Abrechnungskreis"], ["settlements_without_scope", "Abrechnungen ohne Abrechnungskreis"],
  ["economic_plans_without_scope", "Wirtschaftspläne ohne Abrechnungskreis"], ["dunning_without_context", "Mahnungen ohne geprüften Ursprung"],
  ["mandate_originals_without_scope", "Mandatsunterlagen ohne Abrechnungskreis"],
];

function Overview() {
  const [state, setState] = useState<SourceSecurityStatus | null>(null);
  const [inventory, setInventory] = useState<AccessPreparation | null>(null);
  const [statusError, setStatusError] = useState(false);
  const [inventoryError, setInventoryError] = useState(false);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    void Promise.allSettled([
      api.get<SourceSecurityStatus>("/api/access-preparation/source-security").then(value => { if (active) setState(value); }).catch(() => { if (active) setStatusError(true); }),
      api.get<AccessPreparation>("/api/access-preparation").then(value => { if (active) setInventory(value); }).catch(() => { if (active) setInventoryError(true); }),
    ]).then(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [revision]);
  function reload() {
    setState(null); setInventory(null); setStatusError(false); setInventoryError(false); setLoading(true); setRevision(value => value + 1);
  }
  const guidance = state ? sourceSecurityGuidance[state.mode] : null;
  return <div className="grid gap-6 [&>*]:!my-0">
    <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="source-security-heading">
      <h2 id="source-security-heading">Quellschutz für Ihr Team</h2>
      {loading && <ListState loading error={null} empty={null} />}
      {statusError && <Notice tone="error" inView={revision > 0}>Der aktuelle Quellschutz ist nicht verfügbar. Bitte erneut laden.</Notice>}
      {state && guidance && <>
        <div><Badge tone={guidance.tone}>{sourceSecurityLabels[state.mode]}</Badge></div>
        <p>{guidance.meaning}</p>
        <div className="grid gap-2 [&>*]:!my-0"><h3>Nächster Schritt</h3><p>{guidance.next}</p></div>
      </>}
      <div className="actions">
        {guidance && <Link className="link" to={guidance.to}>Zum nächsten Schritt</Link>}
        <Button variant="outline" disabled={loading} onClick={reload}>Status und Bestand neu laden</Button>
      </div>
    </section>
    <section className="card grid gap-4 [&>*]:!my-0" aria-labelledby="inventory-heading">
      <div className="grid gap-2 [&>*]:!my-0"><h2 id="inventory-heading">Offene Punkte im Bestand</h2><p className="text-sm text-muted-foreground">Kategorien können sich überschneiden. Diese Zahlen bestätigen keine Freigabe oder vollständige Prüfung.</p></div>
      {inventoryError && <Notice tone="error" inView={revision > 0}>Die Bestandszahlen sind nicht verfügbar. Bitte erneut laden.</Notice>}
      {inventory && <>
        <p className="text-sm text-muted-foreground">Stand: {formatDateTime(inventory.generated_at)}</p>
        <DataTable staticRows aria-label="Offene Punkte im Bestand"><tbody>{metrics.map(([key, label]) => <tr key={key}>
          <th scope="row">{key === "bank_accounts_without_scope" && inventory.counts[key] > 0 ? <Link className="link" to="/bankkonten?ohne_abrechnungskreis=1">{label}</Link> : label}</th>
          <td>{inventory.counts[key].toLocaleString("de-DE")}</td>
        </tr>)}</tbody></DataTable>
      </>}
    </section>
  </div>;
}

export function PermissionsOverview() {
  const { session } = useAuth();
  return session?.role === "OWNER_ADMIN" ? <Overview key={session.organization_id} /> : <AdminOnlyNotice />;
}

export function PermissionsReviews() {
  const { session } = useAuth();
  if (session?.role !== "OWNER_ADMIN") return <AdminOnlyNotice />;
  return <div className="grid gap-6 [&>*]:!my-0">
    <div className="grid gap-2 [&>*]:!my-0">
      <h2>Offene Prüfungen</h2>
      <p>Die Listen zeigen die jeweils geladenen Einträge. Laden Sie weitere Seiten für den vollständigen Bestand. Prüfvermerke und Quarantäne erteilen keine Teamrechte.</p>
    </div>
    <SourceAdmissionReviewsPage />
    <DunningQuarantinePage />
    <MandateQuarantinePage />
  </div>;
}
