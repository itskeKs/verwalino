import { DataTable } from "../ui/table";
import { ListState } from "../ui/list-state";
import { useEffect, useState } from "react";
import { listEconomicPlans, unitStatement } from "../../api/endpoints";
import { centsFromDecimal, formatBalance, formatDate, formatDirectedMoney, formatMoney } from "../../lib/format";

// The heading „Offen“ already says that a positive amount is owed; an overpaid month is a credit and says so.
const OFFEN = { positive: "", negative: "Guthaben", zero: "" };

interface AmountRow {
  month: string;
  expected: bigint;
  paid: bigint;
  open: bigint;
}

type Account =
  | { kind: "unavailable"; message: string }
  | { kind: "error" }
  | { kind: "account"; rows: AmountRow[]; from: string; through: string; balance: bigint };

export function HausgeldSummary({ unitId, propertyId, today, scopeId }: {
  unitId: string; propertyId: string; today: string; scopeId: string | null;
}) {
  const [account, setAccount] = useState<Account | null>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let current = true;
    async function readAccount(): Promise<Account> {
      // Only a unique, current, finalized plan can supply the unit's booked Hausgeld figures.
      const plans = await listEconomicPlans(propertyId);
      const currentPlans = plans.filter(plan => plan.property_id === propertyId && plan.status === "finalized"
        && !plan.superseded_by_id && plan.period_start <= today && today <= plan.period_end);
      if (currentPlans.length !== 1) return {
        kind: "unavailable",
        message: currentPlans.length === 0
          ? "Kein gültiger finalisierter Wirtschaftsplan verfügbar."
          : "Mehrere finalisierte Wirtschaftspläne gelten für diesen Zeitraum.",
      };
      const plan = currentPlans[0];
      // The server checks the read grant, unit, plan, scope and report period together.
      const statement = await unitStatement(unitId, plan.period_start, today, plan.id, scopeId ?? undefined, today);
      const rows = statement.open_items.filter(item => item.payment_type === "HAUSGELD_VORSCHUSS").map(item => ({
        month: item.period_month && item.period_year ? new Intl.DateTimeFormat("de-DE", { month: "long", year: "numeric" }).format(new Date(item.period_year, item.period_month - 1, 1)) : "—",
        expected: centsFromDecimal(item.soll),
        paid: centsFromDecimal(item.ist),
        open: centsFromDecimal(item.open_amount),
      }));
      return { kind: "account", rows, from: plan.period_start, through: today, balance: centsFromDecimal(statement.balance) };
    }
    void readAccount().then(result => { if (current) setAccount(result); })
      .catch(() => { if (current) setAccount({ kind: "error" }); });
    return () => { current = false; };
  }, [unitId, propertyId, scopeId, today, revision]);

  if (!account || account.kind === "error") return <ListState flush loading={!account} empty={null}
    error={account ? "Hausgeld nicht verfügbar. Prüfen Sie den Abrechnungskreis oder Ihre Berechtigung." : null}
    retry={() => { setAccount(null); setRevision(n => n + 1); }} />;
  if (account.kind === "unavailable") return <p className="today-muted">Hausgeld nicht verfügbar. {account.message}</p>;
  if (account.rows.length === 0) return <ListState flush loading={false} error={null} empty="Kein Hausgeld im ausgewerteten Zeitraum ausgewiesen." />;

  return (
    <div role="region" aria-label="Hausgeldbeträge">
      <DataTable staticRows>
        <caption>Hausgeld <small>{formatDate(account.from)}–{formatDate(account.through)}</small></caption>
        <thead><tr><th scope="col">Monat</th><th scope="col">Soll</th><th scope="col">Gezahlt</th><th scope="col">Offen</th></tr></thead>
        <tbody>
          {account.rows.map((row, index) => (
            <tr key={`${row.month}:${index}`}>
              <th scope="row">{row.month}</th><td>{formatMoney(row.expected)}</td><td>{formatMoney(row.paid)}</td><td><span className="hausgeld-direction">{formatDirectedMoney(row.open, OFFEN)}</span></td>
            </tr>
          ))}
        </tbody>
        <tfoot><tr><th scope="row" colSpan={3}>Saldo der Einheit (inkl. Sonderzahlungen)</th><td><span className="hausgeld-direction">{formatBalance(account.balance)}</span></td></tr></tfoot>
      </DataTable>
    </div>
  );
}
