import { chooseOption } from "../test/select";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { AuthCtx } from "../auth/useAuth";
import * as letters from "../api/letters";
import * as endpoints from "../api/endpoints";
import { api, ApiError } from "../api/client";
import { LettersPage } from "./LettersPage";

const template = { id: "t1", name: "Hinweis", subject: "An {{mieter.name}}", body: "<script>alert(1)</script> {{objekt.adresse}}", created_at: "2026-10-21", updated_at: "2026-10-21" };
const document = { id: "d1", request_id: "r1", template_id: "t1", property_id: "p1", person_id: "person", recipient_name: "Anna Mieter", subject: "An Anna Mieter", as_of: "2026-10-21", created_at: "2026-10-21T12:00:00Z", pdf_url: "/api/letters/documents/d1/pdf" };
function show(role = "CLERK") {
  return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><LettersPage /></AuthCtx.Provider>);
}
async function selectInputs() {
  await screen.findByRole("option", { hidden: true, name: "Hinweis" });
  chooseOption(screen.getByLabelText("Objekt *"), "p1");
  chooseOption(screen.getByLabelText("Vorlage *"), "t1");
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-21" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Briefe erstellen" })).toBeEnabled());
}
beforeEach(() => {
  vi.spyOn(endpoints, "listProperties").mockResolvedValue([{ id: "p1", name: "Gartenhaus" }, { id: "p2", name: "Haupthaus" }] as never);
  vi.spyOn(letters, "listLetterTemplates").mockResolvedValue([template]);
  vi.spyOn(letters, "listLetterDocuments").mockResolvedValue([document]);
  vi.spyOn(letters, "createLetterTemplate").mockResolvedValue({ ...template, id: "t2", name: "Neue Vorlage" });
  vi.spyOn(letters, "updateLetterTemplate").mockResolvedValue({ ...template, body: "Geändert" });
  vi.spyOn(letters, "issueLetters").mockResolvedValue([document]);
});
const scrolled: Element[] = [];
Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value(this: Element) { scrolled.push(this); } });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); scrolled.length = 0; });
it("opens the template editor under the selection, brings it into view, focuses its first field and returns the focus", async () => {
  show(); await selectInputs();
  for (const name of ["Neue Vorlage", "Vorlage bearbeiten"]) {
    const opener = screen.getByRole("button", { name });
    opener.focus(); fireEvent.click(opener);
    const field = screen.getByLabelText("Vorlagenname *");
    expect(field).toHaveFocus();
    const editor = field.closest("section")!;
    expect(scrolled).toContain(editor);
    expect(screen.getByRole("region", { name: "Briefauswahl" }).nextElementSibling).toBe(editor);
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(opener).toHaveFocus();
    scrolled.length = 0;
  }
  const opener = screen.getByRole("button", { name: "Neue Vorlage" });
  opener.focus(); fireEvent.click(opener);
  for (const [label, value] of [["Vorlagenname *", "Neue Vorlage"], ["Betreff *", "Betreff"], ["Brieftext *", "Text"]]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(screen.queryByLabelText("Vorlagenname *")).toBeNull());
  await waitFor(() => expect(screen.getByRole("button", { name: "Neue Vorlage" })).toHaveFocus());
});
it("shows a refused letter right under the selection and brings it into view", async () => {
  vi.mocked(letters.issueLetters).mockRejectedValueOnce(new ApiError(409, "Vorlage geändert."));
  show(); await selectInputs();
  fireEvent.click(screen.getByRole("button", { name: "Briefe erstellen" }));
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Jetzt erstellen" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Vorlage geändert.");
  expect(screen.getByRole("region", { name: "Briefauswahl" }).nextElementSibling).toBe(alert);
  await waitFor(() => expect(scrolled).toContain(alert));
});
it("says that the server cannot be reached, never the browser's own words, when the page cannot load", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  vi.mocked(endpoints.listProperties).mockImplementationOnce(() => api.get("/api/properties"));
  show();
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});
it("requires explicit inputs and confirmation, then shows retained recipient PDFs", async () => {
  show();
  expect(screen.getByLabelText("Stichtag *")).toHaveValue("");
  expect(screen.getByRole("button", { name: "Briefe erstellen" })).toBeDisabled();
  await selectInputs();
  expect(screen.getByText(template.body)).toBeVisible();
  expect(screen.getByText(/Kein HTML/)).toBeVisible();
  expect(screen.getByText('{{vertrag.mietaufstellung}}')).toBeVisible();
  expect(screen.getByText(/Mietbeträge gelten zum gewählten Stichtag/)).toBeVisible();
  expect(screen.getByText(/auch „vertrag.vorauszahlung“ enthält dann diese Aufstellung/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Briefe erstellen" }));
  const dialog = screen.getByRole("dialog", { name: "Briefe verbindlich erstellen?" });
  expect(within(dialog).getByText(/Gartenhaus/)).toBeVisible();
  expect(letters.issueLetters).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: "Jetzt erstellen" }));
  await waitFor(() => expect(letters.issueLetters).toHaveBeenCalledWith({ request_id: expect.any(String), template_id: "t1", property_id: "p1", as_of: "2026-10-21" }));
  const link = await screen.findByRole("link", { name: "PDF für Anna Mieter" });
  expect(link).toHaveAttribute("href", document.pdf_url); expect(link).toHaveAttribute("target", "_blank"); expect(link).toHaveAttribute("rel", "noopener noreferrer");
});
it.each(["READ_ONLY", "UNKNOWN"])("permits history and plaintext template viewing but no writes for %s", async role => {
  show(role); await screen.findByRole("option", { hidden: true, name: "Hinweis" });
  chooseOption(screen.getByLabelText("Objekt *"), "p1");
  chooseOption(screen.getByLabelText("Vorlage *"), "t1");
  expect(await screen.findByRole("link", { name: "PDF für Anna Mieter" })).toBeVisible();
  expect(screen.getByText(template.body)).toBeVisible();
  for (const name of ["Briefe erstellen", "Neue Vorlage", "Vorlage bearbeiten"]) expect(screen.queryByRole("button", { name })).toBeNull();
});
it("creates and updates saved templates without changing issued history", async () => {
  show(); await selectInputs(); await screen.findByRole("link", { name: "PDF für Anna Mieter" });
  fireEvent.click(screen.getByRole("button", { name: "Neue Vorlage" }));
  fireEvent.change(screen.getByLabelText("Vorlagenname *"), { target: { value: "Neue Vorlage" } });
  fireEvent.change(screen.getByLabelText("Betreff *"), { target: { value: "Hallo {{mieter.name}}" } });
  fireEvent.change(screen.getByLabelText("Brieftext *"), { target: { value: "<b>Nur Text</b>" } });
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(letters.createLetterTemplate).toHaveBeenCalledWith({ name: "Neue Vorlage", subject: "Hallo {{mieter.name}}", body: "<b>Nur Text</b>" }));
  await waitFor(() => expect(screen.queryByLabelText("Vorlagenname *")).toBeNull());
  chooseOption(screen.getByLabelText("Vorlage *"), "t1");
  fireEvent.click(screen.getByRole("button", { name: "Vorlage bearbeiten" }));
  fireEvent.change(screen.getByLabelText("Brieftext *"), { target: { value: "Geändert" } });
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(letters.updateLetterTemplate).toHaveBeenCalledWith("t1", { name: template.name, subject: template.subject, body: "Geändert" }));
  expect(screen.getByRole("link", { name: "PDF für Anna Mieter" })).toHaveAttribute("href", document.pdf_url);
});
it("reloads persistent history from the server on remount", async () => {
  const first = show(); await selectInputs(); await screen.findByRole("link", { name: "PDF für Anna Mieter" }); first.unmount();
  show(); await selectInputs(); expect(await screen.findByRole("link", { name: "PDF für Anna Mieter" })).toBeVisible();
  expect(letters.listLetterDocuments).toHaveBeenCalledTimes(2); expect(letters.issueLetters).not.toHaveBeenCalled();
});
it.each([
  ["a lost reply", () => Promise.reject(new TypeError("offline"))],
  ["an accepted answer that cannot be read", () => Promise.resolve(new Response("<html>Wartung</html>", { status: 200 }))],
])("preserves request ID after %s and replaces it after inputs change", async (_, answer) => {
  vi.mocked(letters.issueLetters).mockRestore();
  vi.spyOn(letters, "issueLetters");
  vi.spyOn(globalThis, "fetch").mockImplementation(answer);
  show(); await selectInputs();
  async function issue() {
    fireEvent.click(screen.getByRole("button", { name: "Briefe erstellen" }));
    fireEvent.click(screen.getByRole("button", { name: "Jetzt erstellen" }));
    await screen.findByText(/Ergebnis unklar/);
  }
  await issue(); const first = vi.mocked(letters.issueLetters).mock.calls[0][0].request_id;
  fireEvent.click(screen.getByRole("button", { name: "Vorlage bearbeiten" }));
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  await issue(); expect(vi.mocked(letters.issueLetters).mock.calls[1][0].request_id).toBe(first);
  fireEvent.change(screen.getByLabelText("Stichtag *"), { target: { value: "2026-10-22" } });
  await issue(); expect(vi.mocked(letters.issueLetters).mock.calls[2][0].request_id).not.toBe(first);
});
it("locks issue inputs and duplicate clicks synchronously while busy", async () => {
  let finish!: (value: typeof document[]) => void;
  vi.mocked(letters.issueLetters).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  show(); await selectInputs(); fireEvent.click(screen.getByRole("button", { name: "Briefe erstellen" }));
  const confirm = screen.getByRole("button", { name: "Jetzt erstellen" }); fireEvent.click(confirm); fireEvent.click(confirm);
  expect(letters.issueLetters).toHaveBeenCalledOnce();
  for (const name of ["Objekt *", "Vorlage *", "Stichtag *"]) expect(screen.getByLabelText(name)).toBeDisabled();
  expect(screen.getByRole("button", { name: "Abbrechen" })).toBeDisabled();
  await act(async () => finish([document]));
});
it("ignores obsolete history after switching properties and retries a history error", async () => {
  let finish!: (value: typeof document[]) => void;
  vi.mocked(letters.listLetterDocuments).mockReturnValueOnce(new Promise(resolve => { finish = resolve; })).mockRejectedValueOnce(new ApiError(403, "Kein Zugriff"));
  show(); await selectInputs(); chooseOption(screen.getByLabelText("Objekt *"), "p2");
  await screen.findByText("Kein Zugriff");
  await act(async () => finish([document]));
  expect(screen.queryByRole("link", { name: "PDF für Anna Mieter" })).toBeNull();
  vi.mocked(letters.listLetterDocuments).mockResolvedValue([]);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText("Keine Briefe vorhanden.")).toBeVisible();
});
it("retains template form after save failure and retries initial loading", async () => {
  vi.mocked(letters.listLetterTemplates).mockRejectedValueOnce(new ApiError(500, "Vorlagen nicht verfügbar"));
  show(); await screen.findByText("Vorlagen nicht verfügbar");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" })); await selectInputs();
  vi.mocked(letters.updateLetterTemplate).mockRejectedValueOnce(new ApiError(422, "Ungültige Platzhalter"));
  fireEvent.click(screen.getByRole("button", { name: "Vorlage bearbeiten" }));
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await screen.findByText("Ungültige Platzhalter"); expect(screen.getByLabelText("Brieftext *")).toHaveValue(template.body);
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(letters.updateLetterTemplate).toHaveBeenCalledTimes(2));
});
it.each([
  ["Brieftext *", "Hallo {{gibt.es.nicht}} und {{datum}}", "Den Platzhalter „{{gibt.es.nicht}}“ gibt es nicht."],
  ["Betreff *", "Mahnung {{Mieter.Name}}", "Den Platzhalter „{{Mieter.Name}}“ gibt es nicht."],
  ["Brieftext *", "Guten Tag {{mieter.name", "„{{“ ist hier nicht zulässig."],
  ["Brieftext *", "{% for x in y %}", "„{%“ ist hier nicht zulässig."],
])("names the text the server would refuse in „%s“ at that field and sends nothing: %s", async (label, typed, message) => {
  show(); await selectInputs();
  fireEvent.click(screen.getByRole("button", { name: "Neue Vorlage" }));
  for (const [name, value] of [["Vorlagenname *", "Neue Vorlage"], ["Betreff *", "Betreff"], ["Brieftext *", "Text"], [label, typed]]) {
    fireEvent.change(screen.getByLabelText(name), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  const field = screen.getByLabelText(label);
  expect(screen.getByRole("alert")).toHaveTextContent(message);
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(field).toHaveAccessibleDescription(expect.stringContaining(message));
  expect(field).toHaveFocus();
  expect(letters.createLetterTemplate).not.toHaveBeenCalled();
  // Editing the field takes its message away.
  fireEvent.change(field, { target: { value: "Ohne Platzhalter" } });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(field).not.toHaveAttribute("aria-invalid", "true");
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(letters.createLetterTemplate).toHaveBeenCalledOnce());
});
it("sends a placeholder written with spaces inside the braces, which the server accepts", async () => {
  show(); await selectInputs();
  fireEvent.click(screen.getByRole("button", { name: "Neue Vorlage" }));
  for (const [name, value] of [["Vorlagenname *", "Neue Vorlage"], ["Betreff *", "An {{ mieter.name }}"], ["Brieftext *", "{{{datum}}} {Klammern} 100 %"]]) {
    fireEvent.change(screen.getByLabelText(name), { target: { value } });
  }
  fireEvent.click(screen.getByRole("button", { name: "Vorlage speichern" }));
  await waitFor(() => expect(letters.createLetterTemplate).toHaveBeenCalledWith({ name: "Neue Vorlage", subject: "An {{ mieter.name }}", body: "{{{datum}}} {Klammern} 100 %" }));
});
