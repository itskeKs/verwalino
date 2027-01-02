import { DateField } from "./ui/date-field";
import { Select } from "./ui/select";
import { BreakableText } from "./ui/BreakableText";
import type { BankAccount, CostPaymentBlocker } from "../api/types";
import type { CostPaymentChoice } from "../lib/costPayments";
import { centsFromDecimal, formatDate, formatMoney } from "../lib/format";

/** Declares the payment of the costs that no assigned bank line evidences, one choice per cost (#903). */
export function WegCostPayments({ costs, accounts, choices, onChange }: {
  costs: CostPaymentBlocker[]; accounts: BankAccount[]; choices: Record<string, CostPaymentChoice>;
  onChange: (costId: string, choice: CostPaymentChoice) => void;
}) {
  const empty: CostPaymentChoice = { state: "", date: "", account: "" };
  return <section className="card grid gap-4 [&>*]:!my-0" aria-label="Zahlung der Kosten klären">
    <h2>Zahlung der Kosten klären</h2>
    <p>Kosten werden in dem Jahr umgelegt, in dem sie bezahlt wurden. Für diese Positionen liegt kein zugeordneter Bankumsatz vor.
      Ordnen Sie den Umsatz unter „Bankkonten“ der Position zu, oder erklären Sie hier die Zahlung. Die Erklärung gilt für den
      ganzen offenen Betrag der Position und wird mit der Datengrundlage bestätigt.</p>
    {costs.map(cost => {
      const choice = choices[cost.cost_entry_id] ?? empty;
      const name = `${cost.label}${cost.document_number ? ` · Rechnung ${cost.document_number}` : ""}`;
      return <fieldset key={cost.cost_entry_id} className="min-w-0">
        <legend><BreakableText>{name}</BreakableText> vom {formatDate(cost.invoice_date)} · offen {formatMoney(centsFromDecimal(cost.remainder))}</legend>
        <div className="select-caption-grid form-grid">
          <label><span>Zahlung · <BreakableText>{name}</BreakableText></span>
            <Select value={choice.state} onChange={event => onChange(cost.cost_entry_id, { ...choice, state: event.target.value as CostPaymentChoice["state"] })}>
              <option value="">Bitte wählen</option>
              <option value="paid">Gezahlt am Datum</option>
              <option value="unpaid">Im Abrechnungsjahr nicht gezahlt</option>
            </Select>
          </label>
          {choice.state === "paid" && <>
            <label><span>Zahlungsdatum · <BreakableText>{name}</BreakableText></span>
              <DateField value={choice.date} onChange={event => onChange(cost.cost_entry_id, { ...choice, date: event.target.value })} />
            </label>
            <label><span>Gemeinschaftskonto · <BreakableText>{name}</BreakableText></span>
              <Select value={choice.account} onChange={event => onChange(cost.cost_entry_id, { ...choice, account: event.target.value })}>
                <option value="">Bitte wählen</option>
                {accounts.map(account => <option key={account.id} value={account.id}>{account.label}</option>)}
              </Select>
            </label>
          </>}
        </div>
      </fieldset>;
    })}
  </section>;
}
