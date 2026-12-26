/**
 * Shared display formats (DESIGN.md "Number, money, date and size formats").
 * Money renders from integer cents so amounts never pass through floating
 * point; dates and times render on the Europe/Berlin calendar (DESIGN.md).
 */

const BERLIN_DATE = new Intl.DateTimeFormat("de-DE", {
  timeZone: "Europe/Berlin",
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
});

const BERLIN_DATE_TIME = new Intl.DateTimeFormat("de-DE", {
  timeZone: "Europe/Berlin",
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

type BerlinParts = Record<"day" | "month" | "year" | "hour" | "minute", string>;

/** Parse an ISO value; returns null for input without a valid instant so callers can fall back. A timestamp the API wrote with
 *  Python's `str(datetime)` (`2026-12-24 18:15:40.073756+00:00`: a space instead of the `T`, microseconds) is the same instant. */
function parseInstant(iso: string): Date | null {
  const date = new Date(typeof iso === "string" ? iso.replace(/^(\d{4}-\d{2}-\d{2}) (?=\d{2}:)/, "$1T").replace(/(\.\d{3})\d+/, "$1") : iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

function berlinParts(date: Date, formatter: Intl.DateTimeFormat): BerlinParts {
  const parts = {} as BerlinParts;
  for (const part of formatter.formatToParts(date)) {
    if (part.type !== "literal") parts[part.type as keyof BerlinParts] = part.value;
  }
  return parts;
}

/** Convert an API decimal string such as "1234.56" (or "-119.01") to exact integer cents.
 *  Fractions beyond two decimals round half away from zero, as the backend's round_money does. */
export function centsFromDecimal(value: string): bigint {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) throw new RangeError(`Not an API decimal amount: ${value}`);
  const fraction = (match[3] ?? "") + "000";
  let cents = BigInt(match[2]) * 100n + BigInt(fraction.slice(0, 2));
  if (Number(fraction[2]) >= 5) cents += 1n;
  return match[1] ? -cents : cents;
}

/** Money contract `1.234,56 €`: dot thousands, comma decimals, two digits, sign first. */
export function formatMoney(cents: bigint | number): string {
  const value = typeof cents === "bigint" ? cents : BigInt(Math.trunc(cents));
  const absolute = value < 0n ? -value : value;
  const whole = (absolute / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${value < 0n ? "-" : ""}${whole},${(absolute % 100n).toString().padStart(2, "0")} €`;
}

/**
 * A balance named by its direction instead of a sign (DESIGN.md "Money contract"): the word carries what the sign meant, so the
 * amount has none (`{ word: "Guthaben", amount: "144,60 €" }`). A direction with no word (`""`) leaves the amount alone.
 */
export function directedMoney(cents: bigint, words: { positive: string; negative: string; zero: string }): { word: string; amount: string } {
  return { word: cents > 0n ? words.positive : cents < 0n ? words.negative : words.zero, amount: formatMoney(cents < 0n ? -cents : cents) };
}

/** `directedMoney` in one text, word and amount on one line: `Guthaben 144,60 €`. */
export function formatDirectedMoney(cents: bigint, words: Parameters<typeof directedMoney>[1]): string {
  const { word, amount } = directedMoney(cents, words);
  return word ? `${word} ${amount}` : amount;
}

/**
 * A balance of a rent account or of the Hausgeld of a unit: what is owed reads „Rückstand 500,00 €“, a credit „Guthaben 500,00 €“.
 * Zero has no direction and reads „0,00 €“.
 */
export function formatBalance(cents: bigint): string {
  return formatDirectedMoney(cents, { positive: "Rückstand", negative: "Guthaben", zero: "" });
}

/**
 * The direction words of an amount whose label already names the direction, so an owed amount stays plain: the column „Offen“ and
 * the row „noch nicht fällig“ of a rent account read `144,60 €` while it is owed and `Guthaben 144,60 €` when it is a credit.
 * Zero is plain. Use it with `formatDirectedMoney`.
 */
export const OWED_PLAIN_WORDS = { positive: "", negative: "Guthaben", zero: "" };

/**
 * The direction words of a balance that holds what is not yet due as well, so a positive amount is no arrears: `Offen 1.900,00 €`,
 * a credit `Guthaben 600,00 €`, zero plain (the „Saldo“ of a rent account, the period balance of the open items). Use it with
 * `formatDirectedMoney`; `formatBalance` is for what is due and unpaid („Rückstand“).
 */
export const OPEN_BALANCE_WORDS = { positive: "Offen", negative: "Guthaben", zero: "" };

/** Date contract `TT.MM.JJJJ`: a plain ISO date renders as stored; a timestamp renders its Europe/Berlin calendar date. */
export function formatDate(iso: string): string {
  const plain = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso);
  if (plain) return `${plain[3]}.${plain[2]}.${plain[1]}`;
  if (!/^\d{4}-\d{2}-\d{2}T/.test(iso)) return iso;
  const instant = parseInstant(iso);
  if (!instant) return iso;
  const parts = berlinParts(instant, BERLIN_DATE);
  return `${parts.day}.${parts.month}.${parts.year}`;
}

/** The task API's lease label repeats the separately displayed unit. */
export function formatTaskLeaseLabel(label: string): string {
  const match = /^Vertrag ab (\d{4}-\d{2}-\d{2}) · Einheit [\s\S]+$/.exec(label);
  return match ? `Vertrag ab ${formatDate(match[1])}` : label;
}

/** Date and time contract `TT.MM.JJJJ, HH:MM Uhr` on the Europe/Berlin calendar, without seconds. */
export function formatDateTime(iso: string): string {
  const instant = parseInstant(iso);
  if (!instant) return iso;
  const parts = berlinParts(instant, BERLIN_DATE_TIME);
  return `${parts.day}.${parts.month}.${parts.year}, ${parts.hour}:${parts.minute} Uhr`;
}

/** Elapsed time `42 s`, `2 Min. 5 s`, `1 Std. 2 Min.`: whole seconds under a minute, minutes with seconds under an hour, then hours with minutes. */
export function formatElapsed(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds));
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} Min. ${seconds % 60} s`;
  return `${Math.floor(seconds / 3600)} Std. ${Math.floor((seconds % 3600) / 60)} Min.`;
}

/** Percentage contract `19 %`: decimal comma, no trailing zeros, a normal space; a value that is not a plain decimal renders as stored. */
export function formatPercent(value: string): string {
  const match = /^(-?\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) return value;
  const fraction = (match[2] ?? "").replace(/0+$/, "");
  return `${match[1]}${fraction ? `,${fraction}` : ""} %`;
}

/** IBAN contract: group the stored value in blocks of four. */
export function formatIban(iban: string): string {
  return iban.replace(/\s/g, "").replace(/(.{4})/g, "$1 ").trim();
}

/** An amount as the API stores it (`"1234.56"`) in the money contract; a value that is not an API decimal throws, as `centsFromDecimal` does. */
export function formatDecimalMoney(value: string): string {
  return formatMoney(centsFromDecimal(value));
}

/** A count with its noun in the right number: `1 Kontakt`, `2 Kontakte`, `0 Kontakte`. */
export function countOf(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** A proposal's stored value in a display format (``shown(value, formatDate)``); null stays null, and a value the format cannot read
 *  (an older proposal, a model's odd answer) is shown as stored. One wrapper for every screen that shows a proposal. */
export function shown(value: string | null | undefined, format: (value: string) => string): string | null {
  if (value == null) return null;
  try {
    return format(value);
  } catch {
    return value;
  }
}

/** Preserve the API scale and every digit, even beyond Number precision. */
export function formatDecimal(value: string | null | undefined): string {
  if (!value) return "—";
  const [whole, fraction] = value.split(".");
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + (fraction ? "," + fraction : "");
}

/** Normalize the decimal separator of an area without rounding or accepting grouped input. */
export function areaDecimal(value: string) {
  return value.replace(",", ".");
}

/** A file size for display: bytes below 1 KiB, whole KB below 1 MiB, then MB with one decimal, in the German number format
 *  (`512 B`, `12 KB`, `1,5 MB`, `1.234,0 MB`). The number and its unit are joined by a non-breaking space, so a narrow
 *  screen never wraps between them. One formatter for every screen that lists a document. */
export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes}\u00a0B`;
  const kilobytes = Math.round(bytes / 1024);
  if (kilobytes < 1024) return `${formatDecimal(String(kilobytes))}\u00a0KB`;
  return `${formatDecimal((bytes / 1024 / 1024).toFixed(1))}\u00a0MB`;
}

const monthName = new Intl.DateTimeFormat("de-DE", { month: "long", timeZone: "UTC" });

export function formatMonthYear(month: number | null | undefined, year: number): string {
  return month ? `${monthName.format(new Date(Date.UTC(2026, month - 1, 1)))} ${year}` : String(year);
}
