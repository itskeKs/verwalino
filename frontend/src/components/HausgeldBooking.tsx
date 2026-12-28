import { ListState } from "./ui/list-state";
import { Notice } from "./ui/notice";
import { useConfirm } from "./ui/useConfirm";
import { DataTable } from "./ui/table";
import { DateField } from "./ui/date-field";
import { Select } from "./ui/select";
/**
 * "Hausgeld buchen" on a finalized economic plan: one row per month of one unit (#1126), built by the server from the
 * unit's account: the amount is what the unit still owes for the month and the debtors are the owners of the unit on its
 * due date (owner decision of 2026-12-01 on #1051: one claim per unit, the full amount comes from one of its owners). The
 * user picks the bank account once, the unit and who paid, ticks the months that were paid, adjusts an amount or value
 * date where it differs and confirms once; the server creates and books all payments or none.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { bookHausgeld, getHausgeldBooking, listBankAccounts } from "../api/endpoints";
import type { BankAccount, EconomicPlan, HausgeldBookingRow, OwnerProfile, Payment } from "../api/types";
import { normalizePlanAmount } from "../api/previousPlan";
import { ApiError } from "../api/client";
import { centsFromDecimal, formatIban, formatMoney } from "../lib/format";
import { amountInputValue } from "../lib/germanAmount";

const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

interface Entry {
  amount: string;
  value_date: string;
  selected: boolean;
}

interface Result {
  count: number;
  total: bigint;
  bankAccountId: string;
}

function monthKey(row: Pick<HausgeldBookingRow, "period_year" | "period_month">): string {
  return `${row.period_year}-${row.period_month}`;
}

function cents(amount: string): bigint | null {
  const normalized = normalizePlanAmount(amount);
  return normalized === null ? null : centsFromDecimal(normalized);
}

function countLabel(count: number): string {
  return count === 1 ? "1 Zahlung" : `${count} Zahlungen`;
}

// What is left of a unit's year: months to book, months waiting on a draft, months without a known owner, or "alle gebucht".
function monthsLabel({ open, drafts, unknown }: { open: number; drafts: number; unknown: number }): string {
  const parts = [];
  if (open > 0) parts.push(`${open} offen`);
  if (drafts > 0) parts.push(drafts === 1 ? "1 Entwurf" : `${drafts} Entwürfe`);
  if (unknown > 0) parts.push(`${unknown} Eigentümer unbekannt`);
  return parts.length > 0 ? parts.join(", ") : "alle gebucht";
}

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : String(err);
}

interface Props {
  plan: EconomicPlan;
  /** The owners in the order of their names, as the server lists them. */
  owners: Pick<OwnerProfile, "id">[];
  ownerLabel: (ownerProfileId: string) => string;
  unitLabel: (unitId: string) => string;
}

export function HausgeldBooking({ plan, owners, ownerLabel, unitLabel }: Props) {
  const confirm = useConfirm();
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<HausgeldBookingRow[] | null>(null);
  const [accounts, setAccounts] = useState<BankAccount[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [accountId, setAccountId] = useState("");
  const [unitPick, setUnitPick] = useState("");
  const [payerPick, setPayerPick] = useState("");
  const [entries, setEntries] = useState<Record<string, Entry>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Result | null>(null);

  const load = useCallback(async () => {
    try {
      const [offer, bank] = await Promise.all([getHausgeldBooking(plan.id), listBankAccounts(plan.property_id)]);
      setRows(offer);
      setAccounts(bank.filter(account => account.is_active !== false));
      setLoadError(null);
    } catch (err) {
      setLoadError(message(err));
    }
  }, [plan.id, plan.property_id]);

  useEffect(() => {
    if (open && rows === null && loadError === null) void load();
  }, [open, rows, loadError, load]);

  const units = useMemo(() => {
    const counts = new Map<string, { open: number; drafts: number; unknown: number }>();
    for (const row of rows ?? []) {
      const count = counts.get(row.unit_id) ?? { open: 0, drafts: 0, unknown: 0 };
      if (row.draft) count.drafts += 1;
      else if (!row.booked && row.debtor_ids === null) count.unknown += 1;
      else if (!row.booked) count.open += 1;
      counts.set(row.unit_id, count);
    }
    return [...counts.entries()].sort(([a], [b]) => unitLabel(a).localeCompare(unitLabel(b), "de", { numeric: true }));
  }, [rows, unitLabel]);
  // The only unit is the chosen one without a choice, and so is the only owner of the chosen unit.
  const unitId = unitPick || (units.length === 1 ? units[0][0] : "");
  const unitRows = useMemo(() => (rows ?? []).filter(row => row.unit_id === unitId), [rows, unitId]);
  // The unit's owners in the plan period: everybody who owes one of its months, in the order of the months and, within a
  // month, by name.
  const payers = useMemo(() => {
    const rank = new Map(owners.map((owner, index) => [owner.id, index]));
    const seen: string[] = [];
    for (const row of unitRows) {
      const debtors = [...(row.debtor_ids ?? [])].sort((a, b) => (rank.get(a) ?? rank.size) - (rank.get(b) ?? rank.size));
      for (const id of debtors) if (!seen.includes(id)) seen.push(id);
    }
    return seen;
  }, [unitRows, owners]);
  const payerId = payerPick || (payers.length === 1 ? payers[0] : "");
  // Only the months the chosen payer owes, and the months of unknown debtors, which nobody can pay.
  const payerRows = useMemo(
    () => unitRows.filter(row => row.debtor_ids === null || (payerId !== "" && row.debtor_ids.includes(payerId))),
    [unitRows, payerId],
  );

  // Every month starts unticked, with the open amount of the unit and the plan's due day: the user ticks what was paid.
  useEffect(() => {
    setEntries(Object.fromEntries(payerRows.map(row => [monthKey(row), {
      amount: amountInputValue(row.amount), value_date: row.value_date, selected: false,
    }])));
  }, [payerRows]);

  function update(key: string, change: Partial<Entry>) {
    setEntries(current => ({ ...current, [key]: { ...current[key], ...change } }));
  }

  function selectAllOpen(selected: boolean) {
    setEntries(current => Object.fromEntries(Object.entries(current).map(([key, entry]) => [
      key, payerRows.some(row => monthKey(row) === key && (row.booked || row.draft || row.debtor_ids === null)) ? entry : { ...entry, selected },
    ])));
  }

  const openRows = payerRows.filter(row => !row.booked && !row.draft && row.debtor_ids !== null && entries[monthKey(row)]);
  const allSelected = openRows.length > 0 && openRows.every(row => entries[monthKey(row)].selected);
  const chosen = openRows.filter(row => entries[monthKey(row)].selected);
  const invalidKeys = new Set(chosen.filter(row => {
    const entry = entries[monthKey(row)];
    const amount = cents(entry.amount);
    return amount === null || amount <= 0n || !entry.value_date;
  }).map(monthKey));
  const total = chosen.reduce((sum, row) => sum + (cents(entries[monthKey(row)].amount) ?? 0n), 0n);
  const canBook = !busy && accountId !== "" && chosen.length > 0 && invalidKeys.size === 0;

  async function handleBook() {
    if (!canBook) return;
    const confirmed = await confirm({
      title: `${countLabel(chosen.length)} über zusammen ${formatMoney(total)} für ${unitLabel(unitId)}, gezahlt von ${ownerLabel(payerId)}, buchen?`,
      description: "Nach der Buchung sind die Zahlungen unveränderbar (GoBD). Korrekturen sind nur als Stornobuchung möglich.",
      action: "Buchen",
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const booked: Payment[] = await bookHausgeld(plan.id, {
        bank_account_id: accountId,
        rows: chosen.map(row => ({
          unit_id: row.unit_id, owner_profile_id: payerId, period_year: row.period_year, period_month: row.period_month,
          amount: normalizePlanAmount(entries[monthKey(row)].amount) as string, value_date: entries[monthKey(row)].value_date,
        })),
      });
      setResult({ count: booked.length, total: booked.reduce((sum, payment) => sum + centsFromDecimal(payment.amount), 0n), bankAccountId: accountId });
      await load();
    } catch (err) {
      setError(message(err));
      // A conflict means the offer changed under the form (a month was booked meanwhile): show the real state.
      if (err instanceof ApiError && err.status === 409) await load();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card grid gap-4 [&>*]:!my-0">
      <div className="actions">
        <button type="button" className="btn btn--primary" aria-expanded={open} aria-controls="hausgeld-booking" onClick={() => setOpen(value => !value)}>
          {open ? "Hausgeld-Buchung schließen" : "Hausgeld buchen"}
        </button>
      </div>
      {open && (
        <div id="hausgeld-booking" className="grid gap-4 [&>*]:!my-0">
          <h2>Hausgeld buchen</h2>
          <p>
            Je Einheit und Monat des Plans {plan.plan_year}. Wählen Sie die Einheit und den Zahler und haken Sie die Monate an, die bezahlt wurden. Nach der Buchung sind die Zahlungen unveränderbar (GoBD); Korrekturen sind nur als Stornobuchung möglich.
          </p>
          <ListState loading={!rows && !loadError} error={loadError} retry={() => rows ? void load() : setLoadError(null)}
            empty={rows?.length === 0 ? "Der Plan enthält kein Hausgeld, das gebucht werden kann." : null} />
          {rows && rows.length > 0 && (
            <>
              <div className="select-caption-grid form-grid">
                <label>
                  Bankkonto
                  <Select aria-label="Bankkonto" value={accountId} onChange={e => setAccountId(e.target.value)}>
                    <option value="">-- Bankkonto wählen --</option>
                    {accounts.map(account => (
                      <option key={account.id} value={account.id}>{account.label}{account.iban ? ` (${formatIban(account.iban)})` : ""}</option>
                    ))}
                  </Select>
                </label>
                <label>
                  Einheit
                  <Select aria-label="Einheit" value={unitId} onChange={e => { setUnitPick(e.target.value); setPayerPick(""); setResult(null); setError(null); }}>
                    <option value="">-- Einheit wählen --</option>
                    {units.map(([id, count]) => (
                      <option key={id} value={id}>{unitLabel(id)} – {monthsLabel(count)}</option>
                    ))}
                  </Select>
                </label>
                {unitId !== "" && (
                  <label>
                    Zahler
                    <Select aria-label="Zahler" value={payerId} onChange={e => { setPayerPick(e.target.value); setResult(null); setError(null); }}>
                      <option value="">-- Zahler wählen --</option>
                      {payers.map(id => (
                        <option key={id} value={id}>{ownerLabel(id)}</option>
                      ))}
                    </Select>
                  </label>
                )}
              </div>
              {unitId !== "" && payerId === "" && payers.length > 0 && (
                <p className="text-sm text-muted-foreground">
                  Wählen Sie den Zahler, um die Monate zu sehen, die er schuldet.
                </p>
              )}
              {openRows.length > 0 && (
                <div className="actions">
                  <button type="button" className="btn btn--small" onClick={() => selectAllOpen(!allSelected)}>
                    {allSelected ? "Auswahl aufheben" : "Alle offenen Monate auswählen"}
                  </button>
                </div>
              )}
              {payerRows.length > 0 && (
                <DataTable>
                    <thead>
                      <tr><th><span className="sr-only">Auswahl</span></th><th>Monat</th><th>Betrag (EUR) und Wertstellung</th></tr>
                    </thead>
                    <tbody>
                      {payerRows.map(row => {
                        const key = monthKey(row);
                        const entry = entries[key];
                        const label = `${MONTHS[row.period_month - 1]} ${row.period_year}`;
                        const unknown = row.debtor_ids === null;
                        if (!entry) return null;
                        return (
                          <tr key={key}>
                            <td data-label="">
                              <label className="choice-cell"><input type="checkbox" aria-label={`${label} auswählen`} checked={entry.selected} disabled={row.booked || row.draft || unknown}
                                onChange={e => update(key, { selected: e.target.checked })} /></label>
                            </td>
                            <td>
                              <div>{label}</div>
                              {(row.booked || row.draft) && (
                                <div className="flex flex-wrap gap-2">
                                  {row.booked && <span className="badge badge--confirmed">gebucht</span>}
                                  {row.draft && <span className="badge badge--draft">Entwurf</span>}
                                </div>
                              )}
                            </td>
                            {/* A booked month shows nothing here (the plan's values are not the booked ones): no caption over nothing when the rows stack. */}
                            <td data-label={row.booked && !row.draft && !unknown ? "" : undefined}>
                              {row.draft && <span>Entwurf unter „Zahlungen“ mit Monat buchen oder verwerfen</span>}
                              {unknown && !row.draft && <span className="text-sm text-muted-foreground">Eigentümer unbekannt</span>}
                              {!row.booked && !row.draft && !unknown && (
                                <div className="grid gap-2 sm:grid-cols-2 [&>*]:!my-0">
                                  <input type="text" inputMode="decimal" aria-label={`Betrag ${label}`} value={entry.amount}
                                    aria-invalid={invalidKeys.has(key) ? true : undefined} className="w-full min-w-0"
                                    onChange={e => update(key, { amount: e.target.value })} />
                                  <DateField aria-label={`Wertstellung ${label}`} value={entry.value_date}
                                    aria-invalid={invalidKeys.has(key) ? true : undefined} className="w-full min-w-0"
                                    onChange={e => update(key, { value_date: e.target.value })} />
                                </div>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </DataTable>
              )}
              {invalidKeys.size > 0 && (
                <p className="error-text">Bitte geben Sie für jeden ausgewählten Monat einen Betrag über 0,00 € und ein Wertstellungsdatum an.</p>
              )}
              {error && <Notice tone="error">{error}</Notice>}
              {result && (
                <Notice tone="success" sticky onClose={() => setResult(null)}>
                  {countLabel(result.count)} über {formatMoney(result.total)} gebucht.{" "}
                  <Link className="link underline" to={`/zahlungen?bank_account_id=${result.bankAccountId}&payment_type=HAUSGELD_VORSCHUSS`}>Zahlungen ansehen</Link>
                </Notice>
              )}
              <div className="actions">
                <button type="button" className="btn btn--primary" disabled={!canBook} onClick={handleBook}>
                  {busy ? "Buchen…" : "Ausgewählte Monate buchen"}
                </button>
                {chosen.length > 0 && <span>{countLabel(chosen.length)} · {formatMoney(total)}</span>}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}
