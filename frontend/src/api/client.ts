/**
 * Thin HTTP client wrapping fetch with credentials: "include" for
 * cookie-based session auth.  All /api calls go through this module
 * so the auth cookie is always sent.
 */

export class ApiError extends Error {
  status: number;
  code?: string;
  technicalDetails?: string;
  /** Structured error body (FastAPI `detail` object), when the API sent one. */
  payload?: unknown;

  override toString() {
    return this.message;
  }

  constructor(status: number, message: string, code?: string, technicalDetails?: string, payload?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.technicalDetails = technicalDetails;
    this.payload = payload;
  }
}

// Track explicit API details separately from HTTP status text without changing ApiError.
const errorsWithDetail = new WeakSet<ApiError>();
// An answer without a text of the server: its message is only the HTTP status text, English or (over HTTP/2) empty.
const statusTextOnly = new WeakSet<ApiError>();

// A lost reply is not an HTTP refusal. Preserve the rejection for retry decisions.
const networkFailures = new WeakSet<object>();

const SERVER_UNREACHABLE = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";
// For an answer that says nothing readable about why it failed.
const SERVER_FALLBACK = "Bitte erneut versuchen.";
// The errors that carry only that text: a page with its own wording for an unnamed failure keeps it.
const unworded = new WeakSet<object>();

export function errorMessage(error: unknown, serverFallback?: string): string {
  if (error instanceof Error && networkFailures.has(error)) return SERVER_UNREACHABLE;
  if (serverFallback && error instanceof ApiError && error.status >= 500 && !errorsWithDetail.has(error)) return serverFallback;
  return error instanceof Error ? error.message : String(error);
}

/** The text of a refused form on a public page: the server's own refusal, the hint when the server could not be reached, otherwise
 *  the page's own wording for a failure it cannot name. The browser's text of a lost request ("Failed to fetch") is never shown. */
export function refusalMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiError && !statusTextOnly.has(error)) return error.message;
  return error instanceof Error && networkFailures.has(error) ? SERVER_UNREACHABLE : fallback;
}

/** A failure followed by the next step the page names itself. An unnamed failure has no words of its own, only the server's
 *  request ID, so the next step is the one sentence. */
export function withNextStep(error: unknown, nextStep: string): string {
  const text = errorMessage(error);
  return error instanceof Error && unworded.has(error) ? `${nextStep}${text.slice(SERVER_FALLBACK.length)}` : `${text} ${nextStep}`;
}

function importDetails(detail: { missing_dependencies?: { entity: string; source_ids: string[]; count: number }[]; entity?: string; source_ids?: string[]; count?: number }): string | undefined {
  const items = Array.isArray(detail.missing_dependencies) ? detail.missing_dependencies : detail.entity ? [detail] : [];
  return items.map(item => `Entität: ${item.entity}\nDatensätze: ${item.count ?? "—"}\nQuellkennungen: ${item.source_ids?.join(", ") ?? "—"}`).join("\n\n") || undefined;
}

function financialInputMessage(detail: { blockers?: { code: string }[] }): string {
  const codes = detail.blockers?.map((blocker) => blocker.code) ?? [];
  if (codes.includes("linked_plan_not_current") || codes.includes("linked_plan_scope_mismatch")) return "Bitte einen aktuellen finalisierten Wirtschaftsplan für dasselbe Objekt und denselben Zeitraum verwenden.";
  if (codes.includes("derived_total_stale")) return "Zahlungen wurden geändert. Vorauszahlungen zuerst neu aus den Zahlungen ermitteln und anschließend die Datengrundlage bestätigen.";
  if (codes.includes("owner_payment_coverage_missing")) return "Für jeden Eigentümer muss ein geprüfter Zahlungsbetrag angegeben sein, auch bei 0,00.";
  if (codes.includes("bank_balance_coverage_missing")) return "Bitte für jedes Objektkonto einen geprüften Kontostand angeben, auch bei 0,00.";
  return "Datengrundlage unvollständig oder geändert. Bitte Beträge und Zeitraum prüfen und die Vollständigkeit erneut bestätigen.";
}

let lastErrorRequestId: string | null = null;

export function getLastErrorRequestId(): string | null {
  return lastErrorRequestId;
}

function withRequestId(response: Response, detail: string): string {
  const requestId = response.headers.get("X-Request-ID");
  if (response.status >= 500 && requestId && /^[A-Za-z0-9._-]{8,128}$/.test(requestId)) {
    lastErrorRequestId = requestId;
    return `${detail} (Request-ID: ${requestId})`;
  }
  return detail;
}

async function responseError(response: Response): Promise<ApiError> {
  let detail: string | undefined;
  let code: string | undefined;
  let technicalDetails: string | undefined;
  let payload: unknown;
  try {
    const body = await response.json();
    if (typeof body.detail === "string" && body.detail) {
      detail = body.detail as string;
      // Legacy endpoints send uppercase machine codes as the entire detail.
      if (/^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$/.test(detail)) code = detail;
    } else if (body.detail) {
      if (typeof body.detail.code === "string") code = body.detail.code;
      if (typeof body.detail.message === "string") {
        detail = body.detail.message;
        technicalDetails = importDetails(body.detail);
      } else if (code === "financial_inputs_incomplete") {
        detail = financialInputMessage(body.detail);
      } else detail = "Eingaben unvollständig oder ungültig. Bitte die angegebenen Felder prüfen.";
      payload = body.detail;
    }
  } catch {
    // Use the status text when the response body cannot be parsed.
  }
  // An HTTP/2 answer has no status text, and that of a server failure is English: neither says why.
  const unnamed = detail === undefined && (response.status >= 500 || !response.statusText);
  const error = new ApiError(response.status, withRequestId(response, detail ?? (unnamed ? SERVER_FALLBACK : response.statusText)), code, technicalDetails, payload);
  if (unnamed) unworded.add(error);
  if (detail && response.status >= 500) errorsWithDetail.add(error);
  if (!detail) statusTextOnly.add(error);
  return error;
}

// A rejection that is no cancellation means the connection was lost.
function markLost(error: unknown, signal?: AbortSignal | null) {
  if (error instanceof Error && error.name !== "AbortError" && !signal?.aborted) networkFailures.add(error);
}

// The one place a request leaves the browser: a lost connection is marked, whichever call lost it.
async function send(url: string, options: RequestInit): Promise<Response> {
  try {
    return await fetch(url, options);
  } catch (error) {
    markLost(error, options.signal);
    throw error;
  }
}

// The body arrives after the reply: a connection lost meanwhile is a lost request. An accepted answer that is no JSON (the page
// of a proxy) leaves the outcome unknown, as the server may have saved: a plain error with a German text, not the parser's, and
// never an ApiError, which callers read as the server's answer to the request.
async function read<T>(body: () => Promise<T>, signal?: AbortSignal | null): Promise<T> {
  try {
    return await body();
  } catch (error) {
    if (error instanceof SyntaxError) {
      const unreadable = new Error(SERVER_FALLBACK);
      unworded.add(unreadable);
      throw unreadable;
    }
    markLost(error, signal);
    throw error;
  }
}

async function request<T>(
  url: string,
  options: RequestInit = {},
  responseType: "json" | "blob" | "download" = "json",
): Promise<T> {
  const res = await send(url, {
    ...options,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...options.headers,
    },
  });

  if (!res.ok) throw await responseError(res);

  if (url === "/api/auth/login" || url === "/api/auth/logout") lastErrorRequestId = null;

  // 204 No Content has no body
  if (res.status === 204 && responseType === "json") return undefined as T;

  // A download that also reads what the server says about it in the headers.
  if (responseType === "download") return { blob: await read(() => res.blob(), options.signal), headers: res.headers } as T;

  return read(() => (responseType === "blob" ? res.blob() : res.json()) as Promise<T>, options.signal);
}

export const api = {
  getBlob(url: string, options?: RequestInit): Promise<Blob> {
    return request<Blob>(url, options, "blob");
  },
  getDownload(url: string, options?: RequestInit): Promise<{ blob: Blob; headers: Headers }> {
    return request<{ blob: Blob; headers: Headers }>(url, options, "download");
  },
  get<T>(url: string, options?: RequestInit): Promise<T> {
    return request<T>(url, options);
  },
  post<T>(url: string, body?: unknown, options?: RequestInit): Promise<T> {
    return request<T>(url, {
      ...options,
      method: "POST",
      body: body ? JSON.stringify(body) : undefined,
    });
  },
  put<T>(url: string, body?: unknown): Promise<T> {
    return request<T>(url, {
      method: "PUT",
      body: body ? JSON.stringify(body) : undefined,
    });
  },
  patch<T>(url: string, body?: unknown, options?: RequestInit): Promise<T> {
    return request<T>(url, {
      ...options,
      method: "PATCH",
      body: body ? JSON.stringify(body) : undefined,
    });
  },
  delete<T>(url: string, options?: RequestInit): Promise<T> {
    return request<T>(url, { ...options, method: "DELETE" });
  },
};

/**
 * Upload a file via multipart/form-data.
 * Does NOT set Content-Type header -- the browser sets it with the boundary.
 */
export async function uploadFormData<T>(
  url: string,
  formData: FormData,
): Promise<T> {
  const res = await send(url, {
    method: "POST",
    credentials: "include",
    body: formData,
  });

  if (!res.ok) throw await responseError(res);

  return read(() => res.json() as Promise<T>);
}
