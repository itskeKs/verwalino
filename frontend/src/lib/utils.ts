import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/** Merge Tailwind class names, resolving conflicts (shadcn convention). */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/** One rule for the header row of a page or card: the title on the left, its actions on the right, both centred on one line.
 *  `header-row` is the hook of the one phone rule in index.css: below 900 px the `.actions` group of the row, or its one button, fills it. */
export const headerRow = "header-row flex flex-wrap items-center justify-between gap-4 [&>*]:!my-0";

/** The classes of a `dl` pair, a muted term above its value: one look for every key/value list that is not a table (DESIGN.md). */
export const keyTerm = "text-muted-foreground";
export const keyValue = "font-semibold";

export function canonicalValue(input: string): string | null {
  const trimmed = input.trim();
  const normalized = /^\d{1,3}(?:\.\d{3})+,\d{1,4}$/.test(trimmed)
    ? trimmed.replaceAll(".", "").replace(",", ".") : trimmed;
  const match = /^(\d+)(?:[.,](\d{1,4}))?$/.exec(normalized);
  if (!match) return null;
  const whole = match[1].replace(/^0+(?=\d)/, "");
  if (whole.length > 10) return null;
  return `${whole}.${(match[2] ?? "").padEnd(4, "0")}`;
}
