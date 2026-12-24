import type { PaymentAccountWarningCode } from "../api/types";
import { Notice } from "./ui/notice";

const MESSAGES: Record<PaymentAccountWarningCode, string> = {
  DEPOSIT_ACCOUNT_TYPE_MISMATCH: "Kautionszahlungen gehören auf ein Kautionskonto.",
  RESERVE_ACCOUNT_TYPE_MISMATCH: "Rücklagenzahlungen gehören auf ein Rücklagenkonto.",
};

export function PaymentAccountWarning({ code }: { code: PaymentAccountWarningCode }) {
  return (
    <Notice tone="warning"><strong>Hinweis</strong> <span>{MESSAGES[code]}</span></Notice>
  );
}
