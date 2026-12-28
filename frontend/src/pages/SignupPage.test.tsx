import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { StrictMode } from "react";
import { beforeEach, expect, it, vi } from "vitest";
import { SignupPage, SignupConfirmPage } from "./SignupPage";
import { AppRoutes } from "../App";
import { AuthCtx } from "../auth/useAuth";

const complete = vi.fn();
const password = "A-long-signup-password-123";
const message = "Wenn die Adresse frei ist, haben wir eine E-Mail geschickt";
const tokenKey = "verwalino.signup-confirm-token";
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}
beforeEach(() => {
  complete.mockReset();
  sessionStorage.clear();
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url) => json(url === "/api/meta" ? { deployment_mode: "hosted", version: "0.1.0", legal_documents: { terms: { version: "2026-11-13", url: "https://verwalino.de/nutzungsbedingungen/" }, av_vertrag: { version: "2026-11-13", url: "https://verwalino.de/av-vertrag/" } } } : { message })));
});
function open(path = "/signup") {
  return render(<StrictMode><MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/signup" element={<SignupPage />} />
    <Route path="/signup/confirm" element={<SignupConfirmPage onComplete={complete} />} />
    <Route path="/login" element={<p>Anmeldung</p>} />
  </Routes></MemoryRouter></StrictMode>);
}
async function fill(repeat = password) {
  await screen.findByRole("heading", { name: "Konto erstellen" });
  for (const [label, value] of [["Organisation", "Hausverwaltung mit einem sehr langen deutschen Organisationsnamen GmbH"], ["Name", "Erika Mustermann"], ["E-Mail", "erika@example.test"], ["Passwort", password], ["Passwort wiederholen", repeat]]) {
    fireEvent.change(screen.getByLabelText(label, { exact: true }), { target: { value } });
  }
  await userEvent.click(screen.getByRole("checkbox", { name: /Nutzungsbedingungen/ }));
  await userEvent.click(screen.getByRole("checkbox", { name: /Auftragsverarbeitungsvertrag/ }));
}
it("submits signup once, shows the generic receipt and requests a resend", async () => {
  open(); await fill();
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("status")).toHaveTextContent(message);
  const signup = vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/signup");
  expect(JSON.parse(signup![1]!.body as string)).toMatchObject({ admin_name: "Erika Mustermann", email: "erika@example.test", password, website: "", terms_version: "2026-11-13", av_version: "2026-11-13" });
  expect(screen.queryByLabelText("Passwort", { exact: true })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Erneut senden" }));
  expect(vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/signup/resend")?.[1]).toMatchObject({ method: "POST", body: JSON.stringify({ email: "erika@example.test", website: "" }) });
  expect(await screen.findByRole("status")).toHaveTextContent(message);
});
it("says that the server cannot be reached when the registration is lost, and keeps what was typed", async () => {
  open(); await fill();
  vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Failed to fetch"));
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.getByLabelText("Name", { exact: true })).toHaveValue("Erika Mustermann");
});
it("says that the server cannot be reached when the confirmation is lost", async () => {
  vi.mocked(fetch).mockImplementation(async (url) => {
    if (url === "/api/meta") return json({ deployment_mode: "hosted" });
    throw new TypeError("Failed to fetch");
  });
  open("/signup/confirm?token=private-token");
  fireEvent.change(await screen.findByLabelText("Passwort", { exact: true }), { target: { value: password } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(sessionStorage.getItem(tokenKey)).toBe("private-token");
});
it("names the actions the ten-minute wait applies to on the receipt", async () => {
  open(); await fill();
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  await screen.findByRole("status");
  // The backend shares one ten-minute cooldown between the resend button and a repeated
  // registration of the same address (test_double_submit_and_resend_share_a_persistent_ten_minute_cooldown).
  expect(screen.getByText(/Spam-Ordner/)).toHaveTextContent(
    "Bitte prüfen Sie auch Ihren Spam-Ordner. „Erneut senden“ fordert frühestens 10 Minuten nach der letzten E-Mail einen neuen Link an. Auch eine erneute Registrierung mit derselben Adresse sendet in dieser Zeit keine weitere E-Mail.",
  );
});
it("explains mismatching passwords without submitting and preserves failed form input", async () => {
  open(); await fill("Different-password-123");
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Passwörter stimmen nicht überein");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  expect(screen.getByLabelText("Passwort", { exact: true })).toHaveAccessibleDescription("Verwenden Sie 12 bis 128 Zeichen.");
  expect(vi.mocked(fetch).mock.calls.every(([url]) => url === "/api/meta")).toBe(true);
  fireEvent.change(screen.getByLabelText("Passwort wiederholen"), { target: { value: password } });
  vi.mocked(fetch).mockResolvedValueOnce(json({ detail: "Registrierung derzeit nicht verfügbar." }, 503));
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("derzeit nicht verfügbar");
  expect(screen.getByLabelText("Name", { exact: true })).toHaveValue("Erika Mustermann");
});
it.each(["selfhost", null])("hides signup in mode %s and does not post a token", async (mode) => {
  vi.mocked(fetch).mockResolvedValue(json({ deployment_mode: mode }));
  open("/signup/confirm?token=private-token");
  expect(await screen.findByText("Anmeldung")).toBeInTheDocument();
  expect(vi.mocked(fetch).mock.calls.every(([url]) => url === "/api/meta")).toBe(true);
});
it("confirms via one POST even in StrictMode and continues with the cookie", async () => {
  open("/signup/confirm?token=private-token");
  const chosen = await screen.findByLabelText("Passwort", { exact: true });
  expect(vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/signup/confirm")).toHaveLength(0);
  fireEvent.change(chosen, { target: { value: password } });
  const form = screen.getByRole("button", { name: "E-Mail bestätigen" }).closest("form")!;
  fireEvent.submit(form);
  fireEvent.submit(form);
  await waitFor(() => expect(complete).toHaveBeenCalledOnce());
  const requests = vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/signup/confirm");
  expect(requests).toHaveLength(1);
  expect(requests[0][1]).toMatchObject({ method: "POST", credentials: "include", body: JSON.stringify({ token: "private-token", password }) });
  expect((window.localStorage?.length ?? 0)).toBe(0);
  expect((window.sessionStorage?.length ?? 0)).toBe(0);
});
it("reports a refused confirmation and offers a new registration", async () => {
  vi.mocked(fetch).mockImplementation(async (url) => url === "/api/meta" ? json({ deployment_mode: "hosted" }) : json({ detail: "Bestätigung nicht möglich. Bitte fordern Sie einen neuen Link an." }, 403));
  open("/signup/confirm?token=private-token");
  fireEvent.change(await screen.findByLabelText("Passwort", { exact: true }), { target: { value: password } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bestätigung nicht möglich");
  expect(screen.getByRole("link", { name: "Zur Registrierung" })).toHaveAttribute("href", "/signup");
  expect(complete).not.toHaveBeenCalled();
  expect(sessionStorage.getItem(tokenKey)).toBeNull();
});
it("keeps the confirmation token through a reload and clears it after success", async () => {
  const first = open("/signup/confirm?token=private-token");
  await screen.findByLabelText("Passwort", { exact: true });
  expect(sessionStorage.getItem(tokenKey)).toBe("private-token");
  first.unmount();
  open("/signup/confirm");
  fireEvent.change(await screen.findByLabelText("Passwort", { exact: true }), { target: { value: password } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  await waitFor(() => expect(complete).toHaveBeenCalledOnce());
  expect(vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/signup/confirm")?.[1]?.body).toBe(JSON.stringify({ token: "private-token", password }));
  expect(sessionStorage.getItem(tokenKey)).toBeNull();
});
it.each([403, 422, 503])("clears a refused token but retains it for a retryable failure (%s)", async (status) => {
  vi.mocked(fetch).mockImplementation(async (url) => url === "/api/meta" ? json({ deployment_mode: "hosted" }) : json({ detail: "Bestätigung derzeit nicht verfügbar." }, status));
  const first = open("/signup/confirm?token=private-token");
  fireEvent.change(await screen.findByLabelText("Passwort", { exact: true }), { target: { value: password } });
  expect(sessionStorage.getItem(tokenKey)).toBe("private-token");
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  await screen.findByRole("alert");
  expect(sessionStorage.getItem(tokenKey)).toBe(status === 403 ? null : "private-token");
  first.unmount();
  open("/signup/confirm");
  fireEvent.change(await screen.findByLabelText("Passwort", { exact: true }), { target: { value: password } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  const requests = vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/signup/confirm");
  expect(JSON.parse(requests[1][1]!.body as string).token).toBe(status === 403 ? "" : "private-token");
});
it.each(["selfhost", "hosted"])("offers the login signup link only in hosted mode (%s)", async (mode) => {
  vi.mocked(fetch).mockImplementation(async (url) => json(url === "/api/meta" ? { deployment_mode: mode } : { required: false }));
  render(<AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/login"]}><AppRoutes /></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole("button", { name: "Anmelden" });
  if (mode === "hosted") expect(screen.getByRole("link", { name: "Konto erstellen" })).toHaveAttribute("href", "/signup");
  else expect(screen.queryByRole("link", { name: "Konto erstellen" })).not.toBeInTheDocument();
});
it("routes unauthenticated hosted visitors to the signup form", async () => {
  render(<AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/signup"]}><AppRoutes /></MemoryRouter></AuthCtx.Provider>);
  expect(await screen.findByLabelText("Organisation")).toBeInTheDocument();
});

it("retries a mistyped password with the same confirmation token", async () => {
  vi.mocked(fetch).mockImplementation(async (url, init) => {
    if (url === "/api/meta") return json({ deployment_mode: "hosted" });
    const body = JSON.parse(init!.body as string);
    expect(body.token).toBe("private-token");
    return body.password === password ? json({}) : json({ detail: "Passwort nicht korrekt. Bitte versuchen Sie es erneut." }, 422);
  });
  open("/signup/confirm?token=private-token");
  const field = await screen.findByLabelText("Passwort", { exact: true });
  fireEvent.change(field, { target: { value: "Mistyped-password-123" } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Passwort nicht korrekt");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
  expect(field).toHaveValue("Mistyped-password-123");
  expect(sessionStorage.getItem(tokenKey)).toBe("private-token");
  fireEvent.change(field, { target: { value: password } });
  await userEvent.click(screen.getByRole("button", { name: "E-Mail bestätigen" }));
  await waitFor(() => expect(complete).toHaveBeenCalledOnce());
  expect(sessionStorage.getItem(tokenKey)).toBeNull();
});

it("keeps labelled signup fields disabled during one pending request", async () => {
  open(); await fill();
  let finish: (response: Response) => void = () => {};
  vi.mocked(fetch).mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }));
  const action = screen.getByRole("button", { name: "Konto erstellen" });
  fireEvent.submit(action.closest("form")!);
  fireEvent.submit(action.closest("form")!);
  expect(screen.getByRole("button", { name: "Registrierung läuft …" })).toBeDisabled();
  expect(screen.getByLabelText("Organisation")).toBeDisabled();
  expect(screen.getByLabelText("E-Mail", { exact: true })).toHaveAttribute("autocomplete", "email");
  expect(screen.queryByRole("textbox", { name: "Website" })).not.toBeInTheDocument();
  expect(vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/signup")).toHaveLength(1);
  finish(json({ message }));
  expect(await screen.findByRole("status")).toHaveTextContent(message);
});
it("refuses to submit without both assents and names the documents at the missing box", async () => {
  open(); await fill();
  await userEvent.click(screen.getByRole("checkbox", { name: /Nutzungsbedingungen/ }));
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte bestätigen Sie die aktuellen Nutzungsbedingungen.");
  expect(vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/signup")).toBeUndefined();
  await userEvent.click(screen.getByRole("checkbox", { name: /Nutzungsbedingungen/ }));
  await userEvent.click(screen.getByRole("checkbox", { name: /Auftragsverarbeitungsvertrag/ }));
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Bitte bestätigen Sie den Auftragsverarbeitungsvertrag.");
  expect(vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/signup")).toBeUndefined();
  await userEvent.click(screen.getByRole("checkbox", { name: /Auftragsverarbeitungsvertrag/ }));
  await userEvent.click(screen.getByRole("button", { name: "Konto erstellen" }));
  expect(await screen.findByRole("status")).toHaveTextContent(message);
});
it("shows a repeated mismatch as a new message that takes the focus again", async () => {
  open(); await fill("Different-password-123");
  const button = screen.getByRole("button", { name: "Konto erstellen" });
  await userEvent.click(button);
  const first = await screen.findByRole("alert");
  await userEvent.click(button);
  expect(screen.getByRole("alert")).not.toBe(first);
  expect(screen.getByRole("alert")).toHaveFocus();
});
