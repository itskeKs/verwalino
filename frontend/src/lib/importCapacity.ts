import { formatUploadLimit } from "./uploads";

/** One limit of the import that an export exceeds: the name is the one of the capacity table in `backend/app/core/transfer_capacity.py`. */
export interface ExceededLimit { name: string; figure: number; limit: number }

const SIZES = new Set(["archive_bytes", "expanded_bytes", "metadata_bytes", "decoded_metadata_bytes", "document_bytes", "row_bytes"]);
const LABELS: Record<string, string> = {
  archive_bytes: "Archiv", expanded_bytes: "Entpackt", metadata_bytes: "Metadaten", decoded_metadata_bytes: "Eingelesene Metadaten",
  document_bytes: "Größtes Original", members: "Dateien", rows: "Datensätze", row_bytes: "Größte Datenzeile",
};

function isExceededLimit(value: unknown): value is ExceededLimit {
  if (typeof value !== "object" || value === null) return false;
  const { name, figure, limit } = value as Record<string, unknown>;
  return typeof name === "string" && name in LABELS && Number.isSafeInteger(figure) && Number.isSafeInteger(limit);
}

/**
 * What the export response says about the import: `null` when the archive can be imported (nothing is shown), else the
 * limits it exceeds, in the order the server sent them. Reads `X-Export-Importable` and `X-Export-Exceeded`.
 */
export function readExceededLimits(headers: Headers): ExceededLimit[] | null {
  if (headers.get("X-Export-Importable") !== "false") return null;
  try {
    const parsed: unknown = JSON.parse(headers.get("X-Export-Exceeded") ?? "[]");
    return Array.isArray(parsed) ? parsed.filter(isExceededLimit) : [];
  } catch {
    return [];
  }
}

function figure(name: string, value: number): string {
  return SIZES.has(name) ? formatUploadLimit(value) : value.toLocaleString("de-DE");
}

/** The statement shown under „Daten exportieren“ and in the deletion section; `limits` may be empty when the server named none. */
export function importCapacityStatement(limits: ExceededLimit[]): string {
  const head = "Dieses Archiv kann auf dieser Installation nicht wieder importiert werden";
  const tail = "Es bleibt gültig für eine Installation mit höherer Kapazität.";
  if (limits.length === 0) return `${head}. ${tail}`;
  const detail = limits.map(({ name, figure: value, limit }) => `${LABELS[name]} ${figure(name, value)}, Grenze ${figure(name, limit)}`).join("; ");
  return `${head}: ${limits.length === 1 ? "Es überschreitet die Importgrenze" : "Es überschreitet die Importgrenzen"} (${detail}). ${tail}`;
}
