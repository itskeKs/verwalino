import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { DunningBatch } from "./DunningBatch";

const auth = vi.hoisted(() => ({ session: { role: "CLERK", organization_id: "org", user_id: "user" } }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => auth }));
vi.mock("./AccountingScopeSelector", () => ({ AccountingScopeSelector: (p: { kind: string; capability: string; onChange: (id: string) => void; onValidityChange: (valid: boolean) => void }) => <button type="button" onClick={() => { expect(p.kind).toBe("MIET"); expect(p.capability).toBe("prepare"); p.onChange("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"); p.onValidityChange(true); }}>Vorbereitungskreis wählen</button> }));
const candidates = [1, 2, 3, 4].map(n => ({ lease_agreement_id: `00000000-0000-4000-8000-00000000000${n}`, tenant_profile_id: `tenant${n}`, person_name: `Person ${n}`, unit_number: `${n}`, property_name: "Haus", principal_amount: "0.10", fee_amount: "0.02", interest_amount: "0.00", total_amount: "0.12", level: 1 }));
const props = { periodStart: "2026-01-01", periodEnd: "2026-12-31", properties: [{ id: "property", name: "Haus" }] };
const preview = { candidates, source_digest: "digest" };
// The client as it is, for a call that gets its answer from a faked `fetch`.
const { post } = api;
beforeEach(() => {
  auth.session = { role: "CLERK", organization_id: "org", user_id: "user" };
  vi.spyOn(api, "get").mockResolvedValue({ requires_accounting_scope: false });
  vi.spyOn(api, "post").mockImplementation(async url => url.endsWith("preview") ? preview : candidates.slice(0, 3).map((c, n) => ({ ...c, id: `notice${n}`, status: "draft" })));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
function show() { return render(<MemoryRouter><DunningBatch {...props} /></MemoryRouter>); }
async function prepare() {
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "0.01" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
}
function selectThree() { for (const n of [1, 2, 3]) fireEvent.click(screen.getByRole("checkbox", { name: new RegExp(`Person ${n}`) })); }
async function submitThree() {
  selectThree();
  fireEvent.click(screen.getByRole("button", { name: "Auswahl bestätigen" }));
  const dialog = screen.getByRole("dialog", { name: "Mahnentwürfe anlegen" });
  expect(dialog).toHaveTextContent("3 Mahnentwürfe");
  expect(dialog).toHaveTextContent("0,30 €");
  expect(dialog).toHaveTextContent("0,36 €");
  fireEvent.click(within(dialog).getByRole("button", { name: "Mahnentwürfe anlegen" }));
}
it("loads nothing while closed, requires explicit input and creates only the selected three drafts", async () => {
  show(); expect(api.post).not.toHaveBeenCalled(); expect(api.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  expect(screen.getByLabelText("Mindestrückstand (EUR) *")).toHaveValue("");
  expect(screen.getByLabelText("Stichtag *")).toHaveValue("");
  expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf schließen" }));
  await prepare();
  expect(screen.getAllByRole("checkbox").every(c => !(c as HTMLInputElement).checked)).toBe(true);
  expect(screen.getByRole("button", { name: "Auswahl bestätigen" })).toBeDisabled();
  await submitThree();
  await screen.findByRole("link", { name: "Entwurf 1 öffnen" });
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch", {
    period_start: "2026-01-01", period_end: "2026-12-31", reference_date: "2026-10-01", threshold: "0.01", grace_days: 0,
    lease_agreement_ids: candidates.slice(0, 3).map(c => c.lease_agreement_id), expected_source_digest: "digest", request_id: expect.any(String),
  });
  expect(screen.getByText(/nicht ausgestellt/)).toBeInTheDocument();
});
it.each([["1.200,00", "1200.00"], ["1200,5", "1200.50"], ["1200.00", "1200.00"], ["0,00", "0.00"]])("sends the typed Mindestrückstand %s as %s", async (typed, sent) => {
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: typed } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch/preview", expect.objectContaining({ threshold: sent }));
});
it.each(["1.200", "abc", "-1,00", "1,234.56"])("refuses the typed Mindestrückstand %s with a message that names the field", async typed => {
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: typed } });
  expect(screen.getByRole("alert")).toHaveTextContent("Mindestrückstand (EUR): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(screen.getByLabelText("Mindestrückstand (EUR) *")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByLabelText("Mindestrückstand (EUR) *")).toHaveValue(typed);
  expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeDisabled();
  expect(api.post).not.toHaveBeenCalled();
});
it("shows no refusal while the Mindestrückstand is still empty", () => {
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  expect(screen.queryByRole("alert")).toBeNull();
});
it.each([[1, "1 geeigneter Rückstand oberhalb des Mindestbetrags."], [4, "4 geeignete Rückstände oberhalb des Mindestbetrags."]])(
  "counts %i suitable arrears in the right number", async (count, line) => {
    vi.spyOn(api, "post").mockImplementation(async url => url.endsWith("preview") ? { candidates: candidates.slice(0, count), source_digest: "digest" } : []);
    show(); await prepare();
    expect(screen.getByText(line)).toBeInTheDocument();
  });
it("invalidates the entire preview on edits, scope and inherited period changes", async () => {
  const view = show(); await prepare(); selectThree();
  fireEvent.change(screen.getByLabelText("Karenztage"), { target: { value: "2" } });
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" })); await screen.findByRole("checkbox", { name: /Person 1/ });
  chooseOption(screen.getByLabelText("Immobilie für Abrechnungskreis"), "property");
  fireEvent.click(screen.getByRole("button", { name: "Vorbereitungskreis wählen" }));
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" })); await screen.findByRole("checkbox", { name: /Person 1/ });
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch/preview", expect.objectContaining({ accounting_scope_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" }));
  view.rerender(<MemoryRouter><DunningBatch {...props} periodEnd="2026-11-30" /></MemoryRouter>);
  expect(screen.queryByRole("checkbox")).toBeNull();
});
it("discards a late preview after input changes and exposes a retryable conflict", async () => {
  let resolve!: (value: unknown) => void;
  vi.mocked(api.post).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "1" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "2" } });
  await act(async () => resolve(preview)); expect(screen.queryByRole("checkbox")).toBeNull();
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(409, "Datengrundlage geändert"));
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Datengrundlage geändert");
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
});
it("preserves the exact request UUID and body after an uncertain result, even across disclosure toggles", async () => {
  show(); await prepare();
  vi.mocked(api.post).mockRejectedValueOnce(new Error("Netzwerk unterbrochen"));
  await submitThree(); await screen.findByRole("alert");
  const body = vi.mocked(api.post).mock.calls.at(-1)![1];
  expect(screen.getByLabelText("Mindestrückstand (EUR) *")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf schließen" }));
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.click(screen.getByRole("button", { name: "Identischen Auftrag erneut versuchen" }));
  await screen.findByRole("link", { name: "Entwurf 1 öffnen" });
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch", body);
});
it("offers explicit select-all and hides all controls for read-only sessions", async () => {
  const view = show(); await prepare();
  fireEvent.click(screen.getByRole("button", { name: "Alle geeigneten Rückstände auswählen" }));
  expect(screen.getAllByRole("checkbox").every(c => (c as HTMLInputElement).checked)).toBe(true);
  auth.session = { ...auth.session, role: "READ_ONLY" };
  view.rerender(<MemoryRouter><DunningBatch {...props} /></MemoryRouter>);
  expect(screen.queryByRole("button", { name: /Mahnlauf/ })).toBeNull();
});

it("requires a preparation scope when the session policy demands one and retries unknown policy explicitly", async () => {
  vi.mocked(api.get).mockRejectedValueOnce(new ApiError(403, "Policy nicht zugänglich"))
    .mockResolvedValue({ requires_accounting_scope: true });
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Policy nicht zugänglich");
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "0" } });
  expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText(/Für diesen Mahnlauf einen Mietobjekt-Abrechnungskreis mit Vorbereitungsrecht auswählen\./)).not.toHaveTextContent("MIET");
  expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeDisabled();
  chooseOption(screen.getByLabelText("Immobilie für Abrechnungskreis"), "property");
  fireEvent.click(screen.getByRole("button", { name: "Vorbereitungskreis wählen" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch/preview", expect.objectContaining({ threshold: "0.00", accounting_scope_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" }));
});

it.each([403, 409, 422])("invalidates a rejected creation (%s) without automatically retrying", async status => {
  show(); await prepare();
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(status, `Fehler ${status}`));
  await submitThree();
  expect(await screen.findByRole("alert")).toHaveTextContent(`Fehler ${status}`);
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "Identischen Auftrag erneut versuchen" })).toBeNull();
  expect(screen.getByLabelText("Mindestrückstand (EUR) *")).toBeEnabled();
  expect(api.post).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
  expect(screen.getAllByRole("checkbox").every(c => !(c as HTMLInputElement).checked)).toBe(true);
});

it("retries server failures with the same immutable body and prevents double submission", async () => {
  show(); await prepare();
  vi.mocked(api.post).mockRejectedValueOnce(new ApiError(503, "Server ungewiss"));
  await submitThree(); await screen.findByRole("alert");
  const body = vi.mocked(api.post).mock.calls.at(-1)![1];
  let resolve!: (value: unknown) => void;
  vi.mocked(api.post).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  const retry = screen.getByRole("button", { name: "Identischen Auftrag erneut versuchen" });
  fireEvent.click(retry); fireEvent.click(retry);
  expect(api.post).toHaveBeenCalledTimes(3);
  expect(api.post).toHaveBeenLastCalledWith("/api/dunning/batch", body);
  await act(async () => resolve([{ id: "done", status: "draft" }]));
  await screen.findByRole("link", { name: "Entwurf 1 öffnen" });
});

it("does not resurrect a preview after changing the period away and back", async () => {
  const view = show(); await prepare(); selectThree();
  view.rerender(<MemoryRouter><DunningBatch {...props} periodStart="2026-02-01" /></MemoryRouter>);
  view.rerender(<MemoryRouter><DunningBatch {...props} /></MemoryRouter>);
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(screen.queryByRole("button", { name: "Auswahl bestätigen" })).toBeNull();
});

it("ignores a late preview after a session switch and after unmount", async () => {
  const view = show(); await prepare();
  let resolve!: (value: unknown) => void;
  vi.mocked(api.post).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  auth.session = { ...auth.session, organization_id: "other-org" };
  view.rerender(<MemoryRouter><DunningBatch {...props} /></MemoryRouter>);
  await act(async () => resolve(preview));
  expect(screen.queryByRole("checkbox")).toBeNull();
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  vi.mocked(api.post).mockReturnValueOnce(new Promise(r => { resolve = r; }));
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  view.unmount(); await act(async () => resolve(preview));
  expect(api.post).toHaveBeenCalledTimes(3);
});

it("previews using the organization settings without a manual rate", async () => {
  show(); await prepare();
  expect(screen.queryByLabelText("Basiszinssatz (%)")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
  expect(vi.mocked(api.post).mock.lastCall?.[1]).not.toHaveProperty("base_interest_rate");
});

it("rejects malformed monetary rows visibly instead of showing a partial selectable preview", async () => {
  vi.mocked(api.post).mockResolvedValueOnce({ ...preview, candidates: [{ ...candidates[0], total_amount: "not money" }] });
  show(); fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "0.01" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Ungültiger Geldbetrag");
  expect(screen.queryByRole("checkbox")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  await screen.findByRole("checkbox", { name: /Person 1/ });
});

it("counts one reminder draft as „Mahnentwurf“", async () => {
  vi.spyOn(api, "post").mockImplementation(async url => url.endsWith("preview") ? preview : [{ ...candidates[0], id: "notice0", status: "draft" }]);
  show(); await prepare();
  fireEvent.click(screen.getByRole("checkbox", { name: /Person 1/ }));
  fireEvent.click(screen.getByRole("button", { name: "Auswahl bestätigen" }));
  const dialog = screen.getByRole("dialog", { name: "Mahnentwürfe anlegen" });
  expect(dialog).toHaveTextContent("1 Mahnentwurf: Hauptforderung");
  fireEvent.click(within(dialog).getByRole("button", { name: "Mahnentwürfe anlegen" }));
  expect(await screen.findByText(/1 Mahnentwurf angelegt\./)).toBeVisible();
});

it("counts the one draft of an uncertain run as „Mahnentwurf“", async () => {
  show(); await prepare();
  vi.mocked(api.post).mockRejectedValueOnce(new Error("Netzwerk unterbrochen"));
  fireEvent.click(screen.getByRole("checkbox", { name: /Person 1/ }));
  fireEvent.click(screen.getByRole("button", { name: "Auswahl bestätigen" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Mahnentwürfe anlegen" })).getByRole("button", { name: "Mahnentwürfe anlegen" }));
  expect(await screen.findByText(/^Gespeicherter Auftrag: 1 Mahnentwurf; Zeitraum /)).toBeVisible();
});

it("names an unreachable server in German when the run is checked", async () => {
  vi.restoreAllMocks();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/preview")) throw new TypeError("Failed to fetch");
    return new Response(JSON.stringify({ requires_accounting_scope: false }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf öffnen" }));
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-01" } });
  fireEvent.change(screen.getByLabelText("Mindestrückstand (EUR) *"), { target: { value: "0.01" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Mahnlauf prüfen" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Mahnlauf prüfen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  vi.unstubAllGlobals();
});

const unknownOutcome = "Ergebnis ungewiss. Nur den identischen Auftrag erneut versuchen; keine neuen Entwürfe starten.";
it.each([
  ["an accepted answer that cannot be read", 200, "OK", unknownOutcome],
  ["a server failure without a message", 502, "Bad Gateway", unknownOutcome],
  ["a refusal without a message", 413, "", "Bitte Eingaben/Berechtigungen prüfen und die Vorschau erneut laden."],
])("says one thing after %s", async (_, status, statusText, expected) => {
  show(); await prepare();
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("<html></html>", { status, statusText })));
  vi.mocked(api.post).mockImplementationOnce(post);
  await submitThree();
  expect((await screen.findByRole("alert")).textContent).toBe(expected);
});
