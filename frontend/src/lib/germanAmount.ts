import { centsFromDecimal, formatMoney } from "./format";

/**
 * The one reader of typed EUR amounts (DESIGN.md "Money input"). Accepts `1234,56`, `1.234,56` and the API
 * decimal `1234.56`, up to twelve integer digits and two decimals, and returns the API decimal `1234.56`.
 * A thousands dot is valid only together with the decimal comma: `1.234` alone could be read two ways, so it
 * is refused rather than guessed. Anything else returns null; the empty string is no amount.
 */
export function parseGermanAmount(input: string): string | null {
  const value = input.trim();
  const grouped = /^-?[1-9]\d{0,2}(?:\.\d{3})+,\d{1,2}$/.test(value);
  if (!grouped && !/^-?\d+(?:[.,]\d{1,2})?$/.test(value)) return null;
  const normalized = (grouped ? value.replaceAll(".", "") : value).replace(",", ".");
  const [whole, fraction = ""] = normalized.replace(/^-/, "").split(".");
  const integer = whole.replace(/^0+(?=\d)/, "");
  if (integer.length > 12) return null;
  const amount = `${integer}.${fraction.padEnd(2, "0")}`;
  return normalized.startsWith("-") && amount !== "0.00" ? `-${amount}` : amount;
}

/** The German refusal of a money field, naming the field the way its label does. */
export function amountMessage(label: string, nonNegative = false, positive = false): string {
  if (positive) return `${label}: Bitte einen positiven Betrag wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.`;
  return `${label}: Bitte eine ${nonNegative ? "nichtnegative " : ""}Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.`;
}

/** The first money field of a request that is no amount: its label and the German message that names it. */
export type AmountRefusal = { field: string; message: string };
type Sign = { nonNegative?: boolean; positive?: boolean };

/**
 * Reads the money fields of one request. `required` and `optional` return the API decimal of a valid text;
 * `optional` returns `blank` for an empty text (nothing entered is not zero: a typed `0,00` stays `0.00`).
 * A negative amount is valid unless the field says `nonNegative`; a field that says `positive` (a payment: the
 * direction carries the sign, the database refuses 0 and below) takes no zero either. An invalid text comes back unchanged, so the
 * request can still be shown; `refusal` is then set: the caller shows its message, marks the field and sends nothing.
 */
export function amountReader() {
  let refusal: AmountRefusal | null = null;
  const read = (label: string, text: string, { nonNegative = false, positive = false }: Sign = {}) => {
    const amount = parseGermanAmount(text);
    if (amount !== null && !(nonNegative && amount.startsWith("-")) && !(positive && (amount.startsWith("-") || amount === "0.00"))) return amount;
    refusal ??= { field: label, message: amountMessage(label, nonNegative, positive) };
    return text;
  };
  return {
    required: (label: string, text: string, sign?: Sign): string => read(label, text, sign),
    optional: <Blank extends string | null>(label: string, text: string, blank: Blank, sign?: Sign): string | Blank =>
      text.trim() ? read(label, text, sign) : blank,
    get refusal() { return refusal; },
  };
}

export type AmountReader = ReturnType<typeof amountReader>;

/** A stored API decimal as a money input shows it: `600,00`, `1.250,50`, no euro sign. Anything else stays as stored. */
export function amountInputValue(stored: string | null | undefined): string {
  if (stored == null) return "";
  return /^-?\d+(?:\.\d{1,2})?$/.test(stored) ? formatMoney(centsFromDecimal(stored)).replace(/\s*€$/, "") : stored;
}
