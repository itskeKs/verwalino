import type { BankAssignmentLine, PaymentType } from "../api/types";

// One spelling for each payment type, with the bank-only type kept out of manual payment options.
export const PAYMENT_TYPE_LABELS: Record<PaymentType, string> & Record<string, string> = {
  KALTMIETE: "Kaltmiete",
  NK_VORAUSZAHLUNG: "Betriebskosten-Vorauszahlung",
  HK_VORAUSZAHLUNG: "Heizkosten-Vorauszahlung",
  KAUTION: "Kaution",
  HAUSGELD_VORSCHUSS: "Hausgeld-Vorschuss",
  RUECKLAGENANTEIL: "Rücklagenanteil",
  RUECKLAGENENTNAHME: "Rücklagenentnahme",
  SONDERZAHLUNG: "Sonder-/Nachzahlung",
};

export const BANK_PAYMENT_TYPE_LABELS: Record<BankAssignmentLine["payment_type"], string> & Record<string, string> = {
  ...PAYMENT_TYPE_LABELS,
  NACHZAHLUNG: "Nachzahlung",
};
