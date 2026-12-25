import { centsFromDecimal, formatDecimal, formatMoney } from "./format";

/** What a typed decimal may look like: its decimals and integer digits, the decimals it is padded to, and whether it may be negative. */
interface DecimalShape { decimals: number; integerDigits: number; padTo: number; signed: boolean }
const AMOUNT: DecimalShape = { decimals: 2, integerDigits: 12, padTo: 2, signed: true };
// The API's quantities (consumptions, base areas, shares) are finite, nonnegative, below 10^18 and exact to six decimals.
const QUANTITY: DecimalShape = { decimals: 6, integerDigits: 18, padTo: 0, signed: false };

/**
 * The one reader of typed numbers (DESIGN.md "Money input"): accepts `1234,56`, `1.234,56` and the API decimal `1234.56`
 * and returns the API decimal. A thousands dot is valid only together with the decimal comma, and a dot followed by
 * exactly three digits after one to three leading digits (`1.234`) could be read two ways, so it is refused rather than
 * guessed. Anything else returns null; the empty string is no number.
 */
function parseGermanDecimal(input: string, { decimals, integerDigits, padTo, signed }: DecimalShape): string | null {
  const value = input.trim();
  const sign = signed ? "-?" : "";
  const grouped = new RegExp(`^${sign}[1-9]\\d{0,2}(?:\\.\\d{3})+,\\d{1,${decimals}}$`).test(value);
  const plain = new RegExp(`^${sign}\\d+(?:[.,]\\d{1,${decimals}})?$`).test(value);
  if (!grouped && (!plain || /^-?[1-9]\d{0,2}\.\d{3}$/.test(value))) return null;
  const normalized = (grouped ? value.replaceAll(".", "") : value).replace(",", ".");
  const [whole, fraction = ""] = normalized.replace(/^-/, "").split(".");
  const integer = whole.replace(/^0+(?=\d)/, "");
  if (integer.length > integerDigits) return null;
  const number = fraction || padTo ? `${integer}.${fraction.padEnd(padTo, "0")}` : integer;
  return normalized.startsWith("-") && !/^0(?:\.0*)?$/.test(number) ? `-${number}` : number;
}

/** A typed EUR amount: up to twelve integer digits and two decimals, returned as the API decimal `1234.56`. */
export function parseGermanAmount(input: string): string | null {
  return parseGermanDecimal(input, AMOUNT);
}

/** A typed quantity (a consumption, a base area, a share): nonnegative, up to six decimals, returned as typed, without padding (`1.234,5` is `1234.5`). */
export function parseGermanQuantity(input: string): string | null {
  return parseGermanDecimal(input, QUANTITY);
}

/** The German refusal of a money field, naming the field the way its label does. */
export function amountMessage(label: string, nonNegative = false): string {
  return `${label}: Bitte eine ${nonNegative ? "nichtnegative " : ""}Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.`;
}

/** The German refusal of a quantity field, naming the field the way its label does. */
export function quantityMessage(label: string): string {
  return `${label}: Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma und höchstens sechs Nachkommastellen eingeben.`;
}

/**
 * A stored API quantity as a quantity input shows it: `1.234,5000`, every digit kept. A whole quantity has no thousands
 * dot (`1000`, not `1.000`), because the parser refuses `1.000` as ambiguous. Anything else stays as stored.
 */
export function quantityInputValue(stored: string | null | undefined): string {
  if (stored == null || stored === "") return "";
  if (!/^\d+(?:\.\d+)?$/.test(stored)) return stored;
  return stored.includes(".") ? formatDecimal(stored) : stored;
}

/** The first money field of a request that is no amount: its label and the German message that names it. */
export type AmountRefusal = { field: string; message: string };
type Sign = { nonNegative?: boolean };

/**
 * Reads the number fields of one request. `required` and `optional` return the API decimal of a valid text;
 * `optional` returns `blank` for an empty text (nothing entered is not zero: a typed `0,00` stays `0.00`).
 * A negative amount is valid unless the field says `nonNegative`. An invalid text comes back unchanged, so the
 * request can still be shown; `refusal` is then set: the caller shows its message, marks the field and sends nothing.
 */
export function amountReader() {
  let refusal: AmountRefusal | null = null;
  const read = (label: string, text: string, { nonNegative = false }: Sign = {}) => {
    const amount = parseGermanAmount(text);
    if (amount !== null && !(nonNegative && amount.startsWith("-"))) return amount;
    refusal ??= { field: label, message: amountMessage(label, nonNegative) };
    return text;
  };
  return {
    required: (label: string, text: string, sign?: Sign): string => read(label, text, sign),
    optional: <Blank extends string | null>(label: string, text: string, blank: Blank, sign?: Sign): string | Blank =>
      text.trim() ? read(label, text, sign) : blank,
    /** A typed quantity (a consumption): the API decimal, or the text unchanged with the refusal set. */
    quantity: (label: string, text: string): string => {
      const quantity = parseGermanQuantity(text);
      if (quantity !== null) return quantity;
      refusal ??= { field: label, message: quantityMessage(label) };
      return text;
    },
    get refusal() { return refusal; },
  };
}

export type AmountReader = ReturnType<typeof amountReader>;

/** A stored API decimal as a money input shows it: `600,00`, `1.250,50`, no euro sign. Anything else stays as stored. */
export function amountInputValue(stored: string | null | undefined): string {
  if (stored == null) return "";
  return /^-?\d+(?:\.\d{1,2})?$/.test(stored) ? formatMoney(centsFromDecimal(stored)).replace(/\s*€$/, "") : stored;
}
