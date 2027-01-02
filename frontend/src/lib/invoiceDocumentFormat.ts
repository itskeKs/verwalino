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

// A VAT rate shows at least two decimals (`19,00 %`), more only when stored; unparseable proposals stay as stored.
export function formatVatRate(value: string) {
  const match = /^(-?\d+)(?:\.(\d+))?$/.exec(value);
  return match ? formatDecimal(`${match[1]}.${(match[2] ?? "").padEnd(2, "0")}`) + " %" : value;
}
