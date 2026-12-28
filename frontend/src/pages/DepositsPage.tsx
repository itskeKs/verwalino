import { Notice } from "../components/ui/notice";
import { DataTable } from "../components/ui/table";
import { ListState } from "../components/ui/list-state";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { errorMessage } from "../api/client";
import { listDeposits, listLeases } from "../api/endpoints";
import type { DepositAccount, LeaseRecord } from "../api/types";
import { useAuth } from "../auth/useAuth";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";
import { AccountingScopeSelector } from "../components/AccountingScopeSelector";
import { headerRow } from "../lib/utils";
import { BreakableText } from "../components/ui/BreakableText";

export function DepositsPage() {
  const { session } = useAuth();
  const canWrite = session?.role === "OWNER_ADMIN" || session?.role === "CLERK";
  const [scopeId, setScopeId] = useState<string | null>(null);
  const [scopeValid, setScopeValid] = useState(true);
  const [revision, setRevision] = useState(0);
  const [result, setResult] = useState<{ accounts: DepositAccount[]; leases: LeaseRecord[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let current = true;
    void Promise.resolve().then(async () => {
      if (!current) return;
      setResult(null);
      setError(null);
      setLoading(true);
      if (!scopeValid) {
        setLoading(false);
        return;
      }
      try {
        const [leases, accounts] = await Promise.all([listLeases(), listDeposits(scopeId || undefined)]);
        if (current) setResult({ leases, accounts });
      } catch (err) {
        if (current) setError(errorMessage(err));
      } finally {
        if (current) setLoading(false);
      }
    });
    return () => { current = false; };
  }, [scopeId, scopeValid, revision]);

  function changeScope(id: string | null) {
    setResult(null);
    setError(null);
    setLoading(true);
    setScopeId(id);
  }

  function leaseLabel(id: string): string {
    const lease = result?.leases.find(item => item.id === id);
    return lease
      ? `Mietvertrag ab ${formatDate(lease.valid_from)}${lease.valid_to ? ` bis ${formatDate(lease.valid_to)}` : " (laufend)"}`
      : "Vertragszeitraum nicht verfügbar";
  }

  return (
    <div className="grid gap-6">
      <div className={headerRow}>
        <h1>Kautionen</h1>
        {canWrite && <Link className="btn btn--primary" to="/zahlungen">Zahlung erfassen</Link>}
      </div>
      <div className="card grid gap-4 [&>*]:!my-0">
        <AccountingScopeSelector capability="read" value={scopeId} onChange={changeScope} onValidityChange={setScopeValid} />
        <p className="muted">Kautionen werden getrennt vom Mietsaldo geführt. Zahlungen und Rückzahlungen werden unter Zahlungen mit Typ Kaution erfasst.</p>
        <div className="actions"><button className="btn" disabled={loading || !scopeValid} onClick={() => {
          setResult(null);
          setError(null);
          setLoading(true);
          setRevision(value => value + 1);
        }}>Aktualisieren</button></div>
      </div>
      {!scopeValid && <Notice tone="error">Bitte einen verfügbaren Abrechnungskreis wählen.</Notice>}
      <ListState flush loading={loading} error={error}
        empty={scopeValid && result?.accounts.length === 0 ? "Keine Kautionen vorhanden." : null} />
      {!loading && !error && scopeValid && result && result.accounts.length > 0 && (
          <div className="card grid gap-4 [&>*]:!my-0">
            <DataTable wide>
              <thead><tr>
                <th>Mieter</th><th>Objekt</th><th>Einheit</th>
                {["Soll", "Gezahlt", "Zurück", "Bestand"].map(label => <th key={label} className="numeric">{label}</th>)}
              </tr></thead>
              <tbody>{result.accounts.map(account => (
                <tr key={account.lease_agreement_id}>
                  <td><BreakableText>{account.tenant_name}</BreakableText><div className="muted text-xs">{leaseLabel(account.lease_agreement_id)}</div></td>
                  <td><BreakableText>{account.property_name}</BreakableText></td><td><BreakableText>{account.unit_label}</BreakableText></td>
                  {[account.expected_amount, account.paid_amount, account.refunded_amount, account.held_amount].map((amount, index) => (
                    <td key={index} className="numeric">{formatMoney(centsFromDecimal(amount))}</td>
                  ))}
                </tr>
              ))}</tbody>
            </DataTable>
          </div>
      )}
    </div>
  );
}
