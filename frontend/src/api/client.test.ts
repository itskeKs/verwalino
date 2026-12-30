import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, errorMessage, refusalMessage, uploadFormData, withNextStep } from "./client";

function response(body: unknown, status = 200): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("api client", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  it("stringifies only the user-facing message", () => {
    expect(String(new ApiError(500, "Interner Serverfehler"))).toBe("Interner Serverfehler");
  });

  it("preserves a lost reply as a transport failure and localizes its display", async () => {
    const offline = new TypeError("Failed to fetch");
    vi.mocked(fetch).mockRejectedValue(offline);
    await expect(api.get("/api/properties")).rejects.toBe(offline);
    expect(offline).not.toBeInstanceOf(ApiError);
    expect(offline).not.toHaveProperty("status");
    expect(errorMessage(offline)).toBe("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  });

  it("marks a lost upload as unreachable like any other lost request", async () => {
    const offline = new TypeError("Failed to fetch");
    vi.mocked(fetch).mockRejectedValue(offline);
    await expect(uploadFormData("/api/organizations/import", new FormData())).rejects.toBe(offline);
    expect(errorMessage(offline)).toBe("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  });

  it("keeps the text of a lost reply that no request produced as it is", () => {
    expect(errorMessage(new TypeError("Failed to fetch"))).toBe("Failed to fetch");
  });

  it("words a refused public form: the server's refusal, the unreachable hint, else the page's own fallback", async () => {
    expect(refusalMessage(new ApiError(401, "Ungültige Zugangsdaten."), "Anmeldung fehlgeschlagen")).toBe("Ungültige Zugangsdaten.");
    const offline = new TypeError("Failed to fetch");
    vi.mocked(fetch).mockRejectedValue(offline);
    await api.post("/api/auth/login", {}).catch(() => undefined);
    expect(refusalMessage(offline, "Anmeldung fehlgeschlagen")).toBe("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
    expect(refusalMessage(new Error("render failed"), "Anmeldung fehlgeschlagen")).toBe("Anmeldung fehlgeschlagen");
    expect(refusalMessage("boom", "Anmeldung fehlgeschlagen")).toBe("Anmeldung fehlgeschlagen");
  });

  it("preserves cancellation", async () => {
    const abort = new DOMException("Cancelled", "AbortError");
    vi.mocked(fetch).mockRejectedValue(abort);
    await expect(api.get("/api/properties")).rejects.toBe(abort);
  });

  const call = (upload: boolean) => upload ? uploadFormData("/api/attachments", new FormData()) : api.get("/api/properties");
  // Every way a body is read after its reply has arrived.
  const reads = {
    json: () => call(false), upload: () => call(true),
    file: () => api.getBlob("/api/reports/x"), download: () => api.getDownload("/api/organizations/export"),
  };
  const readers = ["json", "upload", "file", "download"] as const;
  const failing = (reason: unknown) => new Response(new ReadableStream({ start: stream => stream.error(reason) }), { status: 200 });

  it.each(readers)("counts a reply that is lost while it is read as unreachable (%s)", async reader => {
    vi.mocked(fetch).mockResolvedValue(failing(new TypeError("network error")));
    const error = await reads[reader]().catch(reason => reason);
    expect(errorMessage(error)).toBe("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  });

  it.each(readers)("keeps a cancellation while the reply is read (%s)", async reader => {
    const abort = new DOMException("Cancelled", "AbortError");
    vi.mocked(fetch).mockResolvedValue(failing(abort));
    await expect(reads[reader]()).rejects.toBe(abort);
  });

  // Every way a caller sends a request. The type asks for an entry when a method is added to `api`.
  const everyCall: Record<keyof typeof api | "upload", () => Promise<unknown>> = {
    get: () => api.get("/api/x"), post: () => api.post("/api/x", {}), put: () => api.put("/api/x", {}),
    patch: () => api.patch("/api/x", {}), delete: () => api.delete("/api/x"), getBlob: () => api.getBlob("/api/x"),
    getDownload: () => api.getDownload("/api/x"), upload: () => uploadFormData("/api/x", new FormData()),
  };

  // The guard of a class: callers tell a refusal, after which a request key may be dropped, from an unknown outcome by an
  // ApiError and its status. An answer the server accepted may have saved something, so it never arrives as one.
  it.each([200, 201, 202])("never hands an accepted answer (%i) to a caller as an ApiError", async status => {
    expect(Object.keys(everyCall)).toEqual(expect.arrayContaining(Object.keys(api)));
    const refused: string[] = [];
    for (const [name, send] of Object.entries(everyCall)) {
      vi.mocked(fetch).mockResolvedValueOnce(new Response("<html>Wartung</html>", { status }));
      const reason = await send().then(() => undefined, (error: unknown) => error);
      if (reason === undefined) continue; // A file is taken as it comes.
      expect(errorMessage(reason), name).toBe("Bitte erneut versuchen.");
      expect(refusalMessage(reason, "Anmeldung fehlgeschlagen"), name).toBe("Anmeldung fehlgeschlagen");
      expect(withNextStep(reason, "Ergebnis ungewiss."), name).toBe("Ergebnis ungewiss.");
      if (reason instanceof ApiError) refused.push(name);
    }
    expect(refused).toEqual([]);
  });

  it.each([false, true])("words a server failure without a message in German, not with the English status text (upload=%s)", async upload => {
    const failure = (headers?: Record<string, string>) => new Response("<html>Error</html>", { status: 500, statusText: "Internal Server Error", headers });
    vi.mocked(fetch).mockResolvedValueOnce(failure()).mockResolvedValueOnce(failure({ "X-Request-ID": "failure-1234" }));
    const plain = await call(upload).catch(reason => reason);
    expect(plain).toMatchObject({ status: 500, message: "Bitte erneut versuchen." });
    expect(refusalMessage(plain, "Anmeldung fehlgeschlagen")).toBe("Anmeldung fehlgeschlagen");
    expect(withNextStep(plain, "Ergebnis ungewiss.")).toBe("Ergebnis ungewiss.");
    const traced = await call(upload).catch(reason => reason);
    expect(traced).toMatchObject({ message: "Bitte erneut versuchen. (Request-ID: failure-1234)" });
    expect(withNextStep(traced, "Ergebnis ungewiss.")).toBe("Ergebnis ungewiss. (Request-ID: failure-1234)");
  });

  it("puts the next step of a page behind a failure that has words", () => {
    expect(withNextStep(new ApiError(409, "Datengrundlage geändert."), "Bitte erneut prüfen.")).toBe("Datengrundlage geändert. Bitte erneut prüfen.");
  });

  it("words a refusal without a body and without a status text in German", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response("", { status: 502, statusText: "" }));
    const error = await call(false).catch(reason => reason);
    expect(errorMessage(error)).toBe("Bitte erneut versuchen.");
    expect(refusalMessage(error, "Anmeldung fehlgeschlagen")).toBe("Anmeldung fehlgeschlagen");
  });

  it.each(["json", "upload"])("keeps import diagnostics outside the German message for %s", async mode => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: {
      code: "IMPORT_INTEGRITY_REFUSAL",
      message: "Im Archiv fehlen benötigte Abhängigkeiten.",
      missing_dependencies: [{ entity: "person_data_domain", source_ids: ["synthetic-source-id"], count: 1 }],
    } }, 422));
    const error = await (mode === "json" ? api.post("/api/organizations/import") : uploadFormData("/api/organizations/import", new FormData())).catch(reason => reason);
    if (!(error instanceof ApiError)) throw new Error("Expected an API refusal");
    expect(error.message).toBe("Im Archiv fehlen benötigte Abhängigkeiten.");
    expect(error.code).toBe("IMPORT_INTEGRITY_REFUSAL");
    expect(error.technicalDetails).toContain("person_data_domain");
    expect(error.technicalDetails).toContain("synthetic-source-id");
  });

  it.each([false, true])("reads structured quota codes and preserves the German refusal (upload=%s)", async upload => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: { code: "QUOTA_STORAGE_EXCEEDED", message: "Speicherkontingent erschöpft (2 GiB). Sie können keine weiteren Dokumente speichern." } }, 413));
    const pending = upload ? uploadFormData("/api/attachments", new FormData()) : api.post("/api/properties", {});
    await expect(pending).rejects.toMatchObject({ status: 413, code: "QUOTA_STORAGE_EXCEEDED", message: "Speicherkontingent erschöpft (2 GiB). Sie können keine weiteren Dokumente speichern." });
  });

  it("returns a download with the headers the server sent, and still refuses like any request", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response("archive", { headers: { "X-Export-Importable": "false" } }));
    const { blob, headers } = await api.getDownload("/api/organizations/export", { method: "POST" });
    expect(await blob.text()).toBe("archive");
    expect(headers.get("X-Export-Importable")).toBe("false");
    expect(vi.mocked(fetch).mock.calls[0][1]).toMatchObject({ method: "POST", credentials: "include" });
    vi.mocked(fetch).mockResolvedValueOnce(response({ detail: "Bitte warten Sie eine Minute." }, 429));
    await expect(api.getDownload("/api/organizations/export", { method: "POST" })).rejects.toMatchObject({ status: 429, message: "Bitte warten Sie eine Minute." });
  });

  it("includes credentials for JSON requests", async () => {
    vi.mocked(fetch).mockResolvedValue(response({ ok: true }));

    await api.get<{ ok: boolean }>("/api/example");

    expect(fetch).toHaveBeenCalledWith(
      "/api/example",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("turns JSON errors into ApiError with status and detail", async () => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401));

    const error = await api.post("/api/auth/login", { email: "a@example.test" }).catch((reason) => reason);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      name: "ApiError",
      status: 401,
      message: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.",
    } satisfies Partial<ApiError>);
  });

  it.each([
    [undefined, "Bitte erneut versuchen."],
    ["Dienst vorübergehend nicht verfügbar.", "Dienst vorübergehend nicht verfügbar."],
    [{ message: "Bitte später anmelden." }, "Bitte später anmelden."],
  ] as const)("uses the dashboard fallback only for a server failure without a message (%j)", async (detail, expected) => {
    vi.mocked(fetch).mockResolvedValue(response({ detail }, 503));
    const error = await api.get("/api/tasks").catch(reason => reason);
    expect(errorMessage(error, "Bitte erneut versuchen.")).toBe(expected);
  });

  it("returns undefined for 204 responses", async () => {
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 204 }));

    await expect(api.delete("/api/example")).resolves.toBeUndefined();
  });

  it.each([
    ["settlement_period_conflict", "Abrechnungszeitraum überschneidet eine finalisierte Abrechnung dieses Mietvertrags."],
    ["settlement_period_conflict", "Abrechnungszeitraum überschneidet eine finalisierte WEG-Abrechnung dieses Objekts."],
    ["plan_period_conflict", "Der Zeitraum überschneidet einen finalisierten Wirtschaftsplan dieses Objekts."],
    ["plan_period_conflict", "Für diesen Zeitraum gibt es bereits einen finalisierten Wirtschaftsplan dieses Objekts. Änderungen sind nur über eine Korrektur dieses Plans möglich."],
  ])("keeps the German message of a coded period refusal (%s)", async (code, message) => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: { code, message } }, 409));

    await expect(api.post("/api/settlements", {})).rejects.toMatchObject({ status: 409, message });
  });

  it.each([false, true])("shows the server request ID in existing error messages (upload=%s)", async (upload) => {
    const result = response({ detail: "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.", request_id: "failure-1234" }, 500);
    result.headers.set("X-Request-ID", "failure-1234");
    vi.mocked(fetch).mockResolvedValue(result);
    const pending = upload ? uploadFormData("/api/example", new FormData()) : api.get("/api/example");
    await expect(pending).rejects.toMatchObject({ message: "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber. (Request-ID: failure-1234)" });
  });

  it("does not force a JSON content type for multipart requests", async () => {
    vi.mocked(fetch).mockResolvedValue(response({ id: "upload-1" }));
    const body = new FormData();
    body.append("file", new File(["content"], "example.pdf", { type: "application/pdf" }));

    await uploadFormData("/api/example", body);

    expect(fetch).toHaveBeenCalledWith(
      "/api/example",
      expect.objectContaining({
        credentials: "include",
        body,
      }),
    );
    expect(vi.mocked(fetch).mock.calls[0][1]?.headers).toBeUndefined();
  });

  it.each([false, true])("keeps errors useful when a 500 has no request ID header (upload=%s)", async (upload) => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber." }, 500));
    const pending = upload ? uploadFormData("/api/example", new FormData()) : api.get("/api/example");
    await expect(pending).rejects.toMatchObject({ status: 500, message: "Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber." });
  });

  it.each([false, true])("does not show the request ID on 4xx errors (upload=%s)", async (upload) => {
    const result = response({ detail: "Conflict" }, 409);
    result.headers.set("X-Request-ID", "conflict-1234");
    vi.mocked(fetch).mockResolvedValue(result);
    const pending = upload ? uploadFormData("/api/example", new FormData()) : api.get("/api/example");
    await expect(pending).rejects.toMatchObject({ status: 409, message: "Conflict" });
  });
});

it('remembers only a valid server error request ID until login or logout', async () => {
  vi.stubGlobal('fetch', vi.fn());
  const { getLastErrorRequestId } = await import('./client');
  const error = response({ detail: 'Auf dem Server ist ein Fehler aufgetreten. Bitte versuchen Sie es später erneut. Besteht das Problem weiter, wenden Sie sich mit der Request-ID an den Betreiber.' }, 500);
  error.headers.set('X-Request-ID', 'last-failure-123456');
  vi.mocked(fetch).mockResolvedValue(error);
  await api.get('/api/example').catch(() => {});
  expect(getLastErrorRequestId()).toBe('last-failure-123456');
  vi.mocked(fetch).mockResolvedValue(response({}, 200));
  await api.post('/api/auth/logout');
  expect(getLastErrorRequestId()).toBeNull();
});
