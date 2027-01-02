import type { Property } from "../api/types";

/** A MEA figure as the API stores it (`"600.000000"`) in German notation: no trailing zeros, comma decimals, dot thousands (`600`, `1.000`).
 *  A value that is not a plain decimal shows as stored. */
export function formatMeaNumber(value: string): string {
  if (!/^-?\d+(\.\d+)?$/.test(value)) return value;
  return new Intl.NumberFormat("de-DE", { maximumFractionDigits: 6 }).format(Number(value));
}

/** An ownership's MEA share in the same short form; a share that is not recorded shows the empty marker. */
export function formatMeaShare(value: string | null | undefined): string {
  return value ? formatMeaNumber(value) : "—";
}

/** A MEA share of a total: `600 / 1.000`. */
export function formatMeaFraction(share: string, total: string): string {
  return `${formatMeaNumber(share)} / ${formatMeaNumber(total)}`;
}

/** A unit's legal MEA beside the property's confirmed scale (`600 / 1.000`); with an unconfirmed scale the figure stands alone with that remark. */
export function formatLegalMea(mea: string | null, property: Pick<Property, "mea_scale_status" | "mea_denominator">): string {
  if (!mea) return "—";
  if (property.mea_scale_status !== "CONFIRMED" || !Number.isSafeInteger(property.mea_denominator) || !property.mea_denominator) {
    return `${formatMeaNumber(mea)} (Zähler/Skala unbestätigt)`;
  }
  return `${formatMeaNumber(mea)} / ${new Intl.NumberFormat("de-DE").format(property.mea_denominator)}`;
}
