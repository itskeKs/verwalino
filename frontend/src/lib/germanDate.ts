import { formatDate } from "./format";

export function berlinToday() {
  return formatDate(new Date().toISOString()).split(".").reverse().join("-");
}

export function parseGermanDate(text: string, currentYear = Number(berlinToday().slice(0, 4))): string | null {
  text = text.trim();
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  const parts = /^(\d{1,2})[.,](\d{1,2})(?:[.,](\d{2}|\d{4})?)?$/.exec(text)
    ?? /^(\d{2})(\d{2})(\d{2}|\d{4})?$/.exec(text);
  if (!parts && !iso) return null;
  const day = Number(iso?.[3] ?? parts?.[1]);
  const month = Number(iso?.[2] ?? parts?.[2]);
  const enteredYear = iso?.[1] ?? parts?.[3];
  let year = enteredYear ? Number(enteredYear) : currentYear;
  if (enteredYear?.length === 2) {
    const latest = currentYear + 20;
    year += Math.floor((latest - year) / 100) * 100;
  }
  if (year < 1000 || year > 9999) return null;
  const date = new Date(Date.UTC(year, month - 1, day));
  if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
  return date.toISOString().slice(0, 10);
}

export function completeDate(text: string) {
  return /^(?:\d{1,2}[.,]\d{1,2}[.,]\d{4}|\d{8}|\d{4}-\d{2}-\d{2})$/.test(text.trim());
}

export function parseGermanTime(text: string): string | null {
  const parts = /^(\d{1,2})(?:[:.](\d{2}))?$/.exec(text.trim()) ?? /^(\d{2})(\d{2})$/.exec(text.trim());
  if (!parts || Number(parts[1]) > 23 || Number(parts[2] ?? "0") > 59) return null;
  return parts[1].padStart(2, "0") + ":" + (parts[2] ?? "00");
}
