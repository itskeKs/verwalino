import { centsFromDecimal, formatDecimal, formatMoney } from "./format";

/** What a typed decimal may look like: its decimals (`null`: any number of them) and integer digits, the decimals it is padded to, and whether it may be negative. */
interface DecimalShape { decimals: number | null; integerDigits: number; padTo: number; signed: boolean }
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
  const places = decimals === null ? "+" : `{1,${decimals}}`;
  const grouped = new RegExp(`^${sign}[1-9]\\d{0,2}(?:\\.\\d{3})+,\\d${places}$`).test(value);
  const plain = new RegExp(`^${sign}\\d+(?:[.,]\\d${places})?$`).test(value);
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

/** For a quantity whose server side has no limit of decimals (`parseGermanQuantity`). */
export const ANY_DECIMALS = null;

/**
 * A typed quantity (a consumption, a base area, a share): nonnegative, returned as typed, without padding (`1.234,5` is `1234.5`).
 * It has up to six decimals, the limit of the slices the API takes (`HeatingSliceIn`); `decimals` is `ANY_DECIMALS` for a field whose
 * server side has no such limit (a share between 0.50 and 0.70, the consumption of a unit), so a value loaded from there is never refused.
 */
export function parseGermanQuantity(input: string, decimals: number | null = QUANTITY.decimals): string | null {
  return parseGermanDecimal(input, { ...QUANTITY, decimals });
}

/** The German refusal of a money field, naming the field the way its label does. */
export function amountMessage(label: string, nonNegative = false, positive = false): string {
  if (positive) return `${label}: Bitte einen positiven Betrag wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.`;
  return `${label}: Bitte eine ${nonNegative ? "nichtnegative " : ""}Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.`;
}

/** The German refusal of a quantity field, naming the field the way its label does; `decimals` as for `parseGermanQuantity`. */
export function quantityMessage(label: string, decimals: number | null = QUANTITY.decimals): string {
  const limit = decimals === null ? "" : " und höchstens sechs Nachkommastellen";
  return `${label}: Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma${limit} eingeben.`;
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
type Sign = { nonNegative?: boolean; positive?: boolean };

/**
 * Reads the number fields of one request. `required` and `optional` return the API decimal of a valid text;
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
    /** A typed quantity (a consumption): the API decimal, or the text unchanged with the refusal set. */
    quantity: (label: string, text: string, decimals?: number | null): string => {
      const quantity = parseGermanQuantity(text, decimals);
      if (quantity !== null) return quantity;
      refusal ??= { field: label, message: quantityMessage(label, decimals) };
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
