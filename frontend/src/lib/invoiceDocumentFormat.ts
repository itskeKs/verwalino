import { formatDecimal } from "./format";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${formatDecimal((bytes / 1024).toFixed(1))} KB`;
  return `${formatDecimal((bytes / (1024 * 1024)).toFixed(1))} MB`;
}

export function fileTypeLabel(mime: string): string {
  switch (mime) {
    case "application/pdf": return "PDF";
    case "text/xml":
    case "application/xml": return "XML";
    case "image/png": return "PNG-Bild";
    case "image/jpeg": return "JPEG-Bild";
    default: return "Unbekannter Dateityp";
  }
}

// Keep the scale of a stored VAT rate and preserve unparseable proposals.
export function formatVatRate(value: string) {
  return /^-?\d+(?:\.\d+)?$/.test(value) ? formatDecimal(value) + " %" : value;
}
