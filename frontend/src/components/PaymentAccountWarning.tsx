import type { PaymentAccountWarningCode } from "../api/types";
import { Badge } from "./ui/badge";

const MESSAGES: Record<PaymentAccountWarningCode, string> = {
  DEPOSIT_ACCOUNT_TYPE_MISMATCH: "Kautionszahlungen gehören auf ein Kautionskonto.",
  RESERVE_ACCOUNT_TYPE_MISMATCH: "Rücklagenzahlungen gehören auf ein Rücklagenkonto.",
};

export function PaymentAccountWarning({ code }: { code: PaymentAccountWarningCode }) {
  return (
    <p>
      <Badge tone="warning" className="mr-2 align-baseline">Hinweis</Badge>
      <span>{MESSAGES[code]}</span>
    </p>
  );
}
