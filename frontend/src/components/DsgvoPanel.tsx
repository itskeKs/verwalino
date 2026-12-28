import { Notice } from "./ui/notice";
import { DataTable } from "./ui/table";
import { useConfirm } from "./ui/useConfirm";
/**
 * DSGVO admin panel (M9) -- embedded on the person detail page, OWNER_ADMIN only.
 *
 * Shows the data-protection state of a person and what an erasure request would
 * do (RESTRICT if retention-bound, else ANONYMIZE), plus the retention bindings
 * and the governing retention date. Actions:
 *   - Löschung beantragen (Art. 17): restrict-or-anonymize via the engine decision.
 *   - Anonymisieren: explicit purge, refused (409) while still retention-bound.
 *   - Daten anzeigen (Art. 15/20 export).
 *
 * Mutations are confirmed in the app and surface backend 409 reasons.
 */

import { useEffect, useState, useCallback, useRef } from "react";
import {
  getDsgvoStatus,
  getDsgvoExport,
  requestPersonDeletion,
  anonymizePerson,
} from "../api/endpoints";
import type { DsgvoStatus, DsgvoExport, DsgvoBinding } from "../api/types";
import { errorMessage } from "../api/client";
import { Badge } from "./ui/badge";
import { formatDate, formatIban } from "../lib/format";
import { BreakableText } from "./ui/BreakableText";

const BINDING_LABELS: Record<string, string> = {
  COST_ENTRY_VENDOR: "Kostenbeleg (als Dienstleister)",
  SETTLEMENT_ADDRESSEE: "Adressat einer finalisierten Abrechnung",
  FINALIZED_LEASE: "Mietvertrag in finalisierter Betriebskostenabrechnung",
  FINALIZED_OWNERSHIP: "Eigentümer in finalisierter WEG-Abrechnung/Plan",
  DUNNING: "Adressat einer ausgestellten Mahnung",
  BOOKED_PAYMENT: "Empfänger einer gebuchten Zahlung",
};

interface Props {
  personId: string;
  canPrepare: boolean;
  canExport: boolean;
  onChanged?: () => void;
}

export function DsgvoPanel({ personId, canPrepare, canExport, onChanged }: Props) {
  const confirm = useConfirm();
  const generation = useRef(0);
  const [status, setStatus] = useState<DsgvoStatus | null>(null);
  const [exportData, setExportData] = useState<DsgvoExport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(() => {
    setLoading(true);
    setError(null);
    getDsgvoStatus(personId)
      .then(setStatus)
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, [personId]);

  useEffect(() => {
    reload();
    const current = generation.current;
    return () => { generation.current = current + 1; };
  }, [reload]);

  async function runAction(
    fn: () => Promise<DsgvoStatus>,
    action: string,
    confirmation: { title: string; description: string },
  ) {
    const current = generation.current;
    // Both the deletion request and the anonymisation change personal data for good.
    if (!await confirm({ ...confirmation, destructive: true, action }) || current !== generation.current) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const result = await fn();
      setStatus(result);
      setNotice(describeApplied(result.applied));
      onChanged?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function showExport() {
    setExportData(null);
    setBusy(true);
    setError(null);
    try {
      setExportData(await getDsgvoExport(personId));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  if (loading) return null;

  return (
    <div className="card grid gap-4 [&>*]:!my-0">
      <h2>Datenschutz (DSGVO)</h2>

      {error && <Notice tone="error">{error}</Notice>}
      {notice && <Notice tone="success" confirmation onClose={() => setNotice(null)}>{notice}</Notice>}

      {status && (
        <>
          <DataTable>
            <tbody>
              <tr>
                <th scope="row">Status</th>
                <td>{describeState(status)}</td>
              </tr>
              <tr>
                <th scope="row">Beurteilung Löschanfrage</th>
                <td>
                  {status.already_anonymized
                    ? "Bereits anonymisiert"
                    : status.has_active_relationship
                      ? "Löschung blockiert — laufende vertragliche Beziehung"
                      : status.decision === "RESTRICT"
                        ? "Einschränkung (aufbewahrungspflichtig gebunden)"
                        : "Sofort anonymisierbar (keine Bindung)"}
                </td>
              </tr>
              {status.governing_retention_until && (
                <tr>
                  <th scope="row">Aufbewahrung bis</th>
                  <td>
                    {formatDate(status.governing_retention_until)}
                    {status.purgeable_now ? " (abgelaufen — anonymisierbar)" : ""}
                  </td>
                </tr>
              )}
              {status.deletion_requested_at && (
                <tr>
                  <th scope="row">Löschung beantragt am</th>
                  <td>
                    {formatDate(status.deletion_requested_at)}
                  </td>
                </tr>
              )}
            </tbody>
          </DataTable>

          {status.bindings.length > 0 && (
            <div className="grid gap-2 [&>*]:!my-0">
              <strong style={{ fontSize: "14px" }}>Aufbewahrungsbindungen</strong>
              <ul className="grid gap-2 text-sm text-muted-foreground">
                {status.bindings.map((b: DsgvoBinding, i) => (
                  <li key={i}>
                    {bindingLabel(b.kind)}
                    {b.retention_until ? ` — Aufbewahrung bis ${formatDate(b.retention_until)}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {!status.already_anonymized && (
            <div className="actions">
              <button
                className="btn btn--small"
                disabled={busy || !canPrepare}
                onClick={() =>
                  runAction(
                    () => requestPersonDeletion(personId), "Löschung beantragen",
                    {
                      title: "Löschung beantragen?",
                      description: status.decision === "RESTRICT" && !status.has_active_relationship
                        ? "Die Person wird unter Verarbeitungseinschränkung gestellt (aufbewahrungspflichtig gebunden)."
                        : "Ohne Aufbewahrungsbindung werden die Stammdaten sofort anonymisiert.",
                    },
                  )
                }
              >
                Löschung beantragen (Art. 17)
              </button>
              <button
                className="btn btn--small btn--danger"
                disabled={busy || !canPrepare}
                onClick={() =>
                  runAction(
                    () => anonymizePerson(personId), "Anonymisieren",
                    { title: "Personenstammdaten unwiderruflich anonymisieren?", description: "Aufbewahrungspflichtige Belege bleiben unverändert." },
                  )
                }
              >
                Anonymisieren
              </button>
              <button className="btn btn--small" disabled={busy || !canExport} onClick={showExport}>
                Daten anzeigen (Art. 15)
              </button>
            </div>
          )}

          <p className="text-sm text-muted-foreground">
            Aufbewahrungspflichtige Belege (Buchungen, finalisierte Abrechnungen,
            Mahnungen) werden nie verändert; geändert werden ausschließlich die
            Personenstammdaten. Fristen/Aufbewahrungsdauer sind provisorisch
            und fachlich zu bestätigen.
          </p>

          {exportData && (
            <div className="grid gap-4 border border-border p-4">
              <p className="text-sm font-semibold">Auskunft (Art. 15/20 DSGVO)</p>

              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Stammdaten
              </p>
              <DataTable>
                <tbody>
                  {personRows(exportData.person).map(([k, v]) => (
                    <tr key={k}>
                      <th scope="row">{k}</th>
                      <td><BreakableText>{v}</BreakableText></td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>

              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Rollen
              </p>
              <div className="flex flex-wrap gap-2">
                {roleChips(exportData.roles).length === 0 ? (
                  <span className="text-sm text-muted-foreground">keine Rollen</span>
                ) : (
                  roleChips(exportData.roles).map((c) => (
                    <Badge key={c} tone="default">
                      {c}
                    </Badge>
                  ))
                )}
              </div>

              <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Aufbewahrungsbindungen
              </p>
              {exportData.retention_bindings.length === 0 ? (
                <p className="text-sm text-muted-foreground">keine</p>
              ) : (
                <ul className="grid gap-4 text-sm">
                  {exportData.retention_bindings.map((b, i) => (
                    <li key={i} className="text-foreground">
                      {bindingLabel(b.kind)}
                      {b.retention_until ? ` — bis ${formatDate(b.retention_until)}` : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function bindingLabel(kind: string): string {
  return BINDING_LABELS[kind] ?? "Unbekannte Bindung";
}

function describeState(s: DsgvoStatus): string {
  if (s.already_anonymized) return "Anonymisiert";
  if (s.processing_restricted) return "Verarbeitung eingeschränkt (Art. 18)";
  return "Aktiv";
}

function describeApplied(applied: string): string {
  switch (applied) {
    case "RESTRICTED":
      return "Verarbeitungseinschränkung gesetzt (aufbewahrungspflichtig gebunden).";
    case "ANONYMIZED":
      return "Personenstammdaten anonymisiert.";
    case "NONE_ALREADY_ANONYMIZED":
      return "Person war bereits anonymisiert.";
    default:
      return "Aktion ausgeführt.";
  }
}

function personRows(p: Record<string, string | null>): [string, string][] {
  const rows: [string, string][] = [];
  const add = (label: string, value?: string | null) => {
    if (value) rows.push([label, value]);
  };
  add("Vorname", p.first_name);
  add("Nachname", p.last_name);
  add("Firma", p.company_name);
  add("E-Mail", p.email);
  add("Telefon", p.phone);
  add("Straße", p.street);
  const ort = [p.zip_code, p.city].filter(Boolean).join(" ");
  add("Ort", ort || null);
  add("IBAN", p.iban && formatIban(p.iban));
  add("BIC", p.bic);
  add("Bank", p.bank_name);
  if (p.created_at) add("Angelegt", formatDate(p.created_at));
  return rows;
}

function roleChips(roles: DsgvoExport["roles"]): string[] {
  const chips: string[] = [];
  if (roles.vendor_ids.length) chips.push(`Dienstleister (${roles.vendor_ids.length})`);
  if (roles.tenant_profile_ids.length)
    chips.push(`Mieter (${roles.tenant_profile_ids.length})`);
  if (roles.owner_profile_ids.length)
    chips.push(`Eigentümer (${roles.owner_profile_ids.length})`);
  return chips;
}
