import { formatDecimal } from "./format";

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
