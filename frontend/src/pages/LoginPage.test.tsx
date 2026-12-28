import { AppRoutes } from "../App";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../auth/AuthContext";
import { useAuth } from "../auth/useAuth";
import { LoginPage } from "./LoginPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("LoginPage", () => {
  it("shows the generic API error and disables submit while pending", async () => {
    let resolveLogin: ((response: Response) => void) | undefined;
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401))
        .mockImplementationOnce(
          () => new Promise<Response>((resolve) => {
            resolveLogin = resolve;
          }),
        ),
    );
    const user = userEvent.setup();

    render(
      <MemoryRouter><AuthProvider>
        <LoginPage />
      </AuthProvider></MemoryRouter>,
    );

    await user.type(screen.getByLabelText("E-Mail"), "alpha@example.test");
    await user.type(screen.getByLabelText("Passwort"), "not-the-right-password");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(screen.getByRole("button", { name: "Anmeldung läuft …" })).toBeDisabled();
    expect(screen.getByRole("form", { name: "Anmelden" })).toHaveAttribute("aria-busy", "true");
    expect(screen.getByLabelText("E-Mail")).toBeDisabled();
    expect(screen.getByLabelText("Passwort")).toBeDisabled();

    resolveLogin?.(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401));

    expect(await screen.findByRole("alert")).toHaveTextContent("Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.");
    await waitFor(() => expect(screen.getByRole("alert")).toHaveFocus());
    expect(screen.getByLabelText("E-Mail")).toHaveValue("alpha@example.test");
    expect(screen.getByLabelText("Passwort")).toHaveAttribute("autocomplete", "current-password");
    expect(screen.getByRole("button", { name: "Anmelden" })).toBeEnabled();
  });

  it("asks for the code after the password of an enrolled account and shows the generic refusal", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn()
        .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
        .mockResolvedValueOnce(
          jsonResponse({
            user_id: "u1",
            organization_id: "o1",
            role: "CLERK",
            second_factor_required: true,
            second_factor_enrolment_required: false,
            pending_token: "pending-token",
          }),
        )
        .mockResolvedValueOnce(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401)),
    );
    const user = userEvent.setup();

    render(
      <MemoryRouter><AuthProvider>
        <LoginPage />
      </AuthProvider></MemoryRouter>,
    );

    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(await screen.findByLabelText("6-stelliger Code")).toBeInTheDocument();
    expect(screen.getByText(/sabine@example\.test/)).toBeInTheDocument();

    await user.type(screen.getByLabelText("6-stelliger Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.");
    // A wrong code is refused exactly like a wrong password, with the same message.
  });

  it("says that the server cannot be reached when the password request is lost, and keeps what was typed", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated" }, 401))
      .mockRejectedValueOnce(new TypeError("Failed to fetch")));
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(screen.getByLabelText("E-Mail"), "alpha@example.test");
    await user.type(screen.getByLabelText("Passwort"), "not-the-right-password");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
    expect(alert).not.toHaveTextContent("Anmeldung fehlgeschlagen");
    expect(screen.getByLabelText("E-Mail")).toHaveValue("alpha@example.test");
    expect(screen.getByRole("button", { name: "Anmelden" })).toBeEnabled();
  });

  it("says that the server cannot be reached when the code request is lost", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated" }, 401))
      .mockResolvedValueOnce(jsonResponse({ user_id: "u1", organization_id: "o1", role: "CLERK", second_factor_required: true,
        second_factor_enrolment_required: false, pending_token: "pending-token" }))
      .mockRejectedValueOnce(new TypeError("Failed to fetch")));
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await user.type(await screen.findByLabelText("6-stelliger Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
    expect(screen.getByLabelText("6-stelliger Code")).toHaveValue("123456");
  });

  it("shows the whole refusal sentence for a failure it cannot name", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(new Response("<html></html>", { status: 200 }))
      .mockResolvedValueOnce(jsonResponse({ second_factor_required: true, pending_token: "pending-token" }))
      .mockResolvedValueOnce(new Response("<html></html>", { status: 200 })));
    const refusal = "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.";
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect((await screen.findByRole("alert")).textContent).toBe(refusal);
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await user.type(await screen.findByLabelText("6-stelliger Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect((await screen.findByRole("alert")).textContent).toBe(refusal);
  });

  // A proxy in front of a stopped app answers without a sentence of the server; HTTP/2 has no status text either.
  it.each(["Bad Gateway", ""])("never shows the status text „%s“ of an answer without a sentence of the server", async statusText => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(new Response("<html></html>", { status: 502, statusText })));
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut.");
  });

  it("offers the one-time recovery code when the authenticator app is not at hand", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn()
        .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
        .mockResolvedValueOnce(
          jsonResponse({
            user_id: "u1",
            organization_id: "o1",
            role: "CLERK",
            second_factor_required: true,
            second_factor_enrolment_required: false,
            pending_token: "pending-token",
          }),
        ),
    );
    const user = userEvent.setup();

    render(
      <MemoryRouter><AuthProvider>
        <LoginPage />
      </AuthProvider></MemoryRouter>,
    );

    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    await user.click(await screen.findByRole("button", { name: "Authenticator-App nicht zur Hand?" }));
    expect(screen.getByLabelText("Wiederherstellungscode")).toBeInTheDocument();
  });
});

it.each([true, false])("offers password recovery only with available mail (%s)", (available) => {
  render(<MemoryRouter><AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><LoginPage mailAvailable={available} /></AuthCtx.Provider></MemoryRouter>);
  if (available) expect(screen.getByRole("link", { name: "Passwort vergessen?" })).toHaveAttribute("href", "/passwort-vergessen");
  else expect(screen.queryByRole("link", { name: "Passwort vergessen?" })).not.toBeInTheDocument();
});

it.each([true, false, undefined])("uses public metadata to show or hide recovery (%s)", async (available) => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url) => jsonResponse(url === "/api/meta"
    ? { deployment_mode: "selfhost", mail_available: available }
    : { required: false })));
  render(<MemoryRouter initialEntries={["/login"]}><AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><AppRoutes /></AuthCtx.Provider></MemoryRouter>);
  await screen.findByRole("button", { name: "Anmelden" });
  if (available === true) expect(screen.getByRole("link", { name: "Passwort vergessen?" })).toBeInTheDocument();
  else expect(screen.queryByRole("link", { name: "Passwort vergessen?" })).not.toBeInTheDocument();
});

describe("LoginPage second step (issue #208, user check step 4)", () => {
  const principal = { user_id: "u1", organization_id: "o1", role: "CLERK" };

  // The application replaces the login page as soon as the auth context holds a session.
  function Gate() {
    const { session } = useAuth();
    return session ? <p>Anwendung geöffnet</p> : <LoginPage />;
  }

  function stubSignIn(answer: Record<string, unknown>) {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(jsonResponse({ ...principal, second_factor_required: true, pending_token: "pending-token" }))
      .mockResolvedValueOnce(jsonResponse({ ...principal, ...answer }))
      .mockResolvedValueOnce(jsonResponse(principal));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  async function signInToSecondStep(user: ReturnType<typeof userEvent.setup>) {
    render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    await user.type(await screen.findByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await screen.findByLabelText("6-stelliger Code");
  }

  it("lets a long address in the heading text of the second step break inside the card", async () => {
    stubSignIn({});
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    const address = `${"verwaltung".repeat(5)}@example.test`;
    await user.type(await screen.findByLabelText("E-Mail"), address);
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await screen.findByLabelText("6-stelliger Code");
    expect(screen.getByText(address)).toHaveClass("breakable-token");
  });

  it.each([
    [9, "Angemeldet. Es verbleiben 9 Wiederherstellungscodes."],
    [1, "Angemeldet. Es verbleibt 1 Wiederherstellungscode."],
    [0, "Angemeldet. Es verbleiben 0 Wiederherstellungscodes."],
  ])("keeps the %s remaining recovery codes on screen until Weiter", async (remaining, receipt) => {
    stubSignIn({ recovery_codes_remaining: remaining });
    const user = userEvent.setup();
    await signInToSecondStep(user);

    await user.click(screen.getByRole("button", { name: "Authenticator-App nicht zur Hand?" }));
    await user.type(screen.getByLabelText("Wiederherstellungscode"), "ABCD-EFGH");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(await screen.findByRole("status")).toHaveTextContent(receipt);
    // The login page is not replaced by the application while the receipt is read.
    expect(screen.queryByText("Anwendung geöffnet")).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(3);

    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(await screen.findByText("Anwendung geöffnet")).toBeInTheDocument();
    expect(fetch).toHaveBeenLastCalledWith("/api/auth/session", expect.objectContaining({ credentials: "include" }));
  });

  it("opens the application at once after a code from the authenticator app", async () => {
    stubSignIn({});
    const user = userEvent.setup();
    await signInToSecondStep(user);

    await user.type(screen.getByLabelText("6-stelliger Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(await screen.findByText("Anwendung geöffnet")).toBeInTheDocument();
  });

  it("names the recovery code in the heading and offers the way back to the password", async () => {
    stubSignIn({});
    const user = userEvent.setup();
    await signInToSecondStep(user);
    expect(screen.getByRole("heading", { name: "Code aus der Authenticator-App" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Authenticator-App nicht zur Hand?" }));
    expect(screen.getByRole("heading", { name: "Wiederherstellungscode eingeben" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Code aus der Authenticator-App" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Zurück zur Anmeldung" }));
    expect(screen.getByRole("heading", { name: "Anmelden" })).toBeInTheDocument();
    expect(screen.getByLabelText("E-Mail")).toHaveValue("sabine@example.test");
    expect(screen.getByLabelText("Passwort")).toHaveValue("");
  });
});

describe("LoginPage hint for an account that lost its second factor", () => {
  const principal = { user_id: "u1", organization_id: "o1", role: "CLERK" };
  const hint = "Weder Authenticator-App noch Wiederherstellungscodes mehr? Bitten Sie eine Person mit Admin-Rechten in Ihrer Organisation, den zweiten Faktor zurückzusetzen. Gibt es niemanden, wenden Sie sich an den Betreiber dieser verwalino-Installation.";

  async function signInToSecondStep(user: ReturnType<typeof userEvent.setup>) {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(jsonResponse({ ...principal, second_factor_required: true, pending_token: "pending-token" })));
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(await screen.findByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    expect(screen.queryByText(/Admin-Rechten/)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await screen.findByLabelText("6-stelliger Code");
  }

  it("names whom to ask on the code step, which only an account with a factor reaches", async () => {
    const user = userEvent.setup();
    await signInToSecondStep(user);
    expect(screen.getByText(/Admin-Rechten/)).toHaveTextContent(hint);
  });

  it("names whom to ask on the recovery step too", async () => {
    const user = userEvent.setup();
    await signInToSecondStep(user);
    await user.click(screen.getByRole("button", { name: "Authenticator-App nicht zur Hand?" }));
    expect(screen.getByLabelText("Wiederherstellungscode")).toBeInTheDocument();
    expect(screen.getByText(/Admin-Rechten/)).toHaveTextContent(hint);
  });

  it("keeps the refused password generic: the hint appears on neither the form nor its alert", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401)));
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><LoginPage /></AuthProvider></MemoryRouter>);
    await user.type(await screen.findByLabelText("E-Mail"), "unknown@example.test");
    await user.type(screen.getByLabelText("Passwort"), "not-the-right-password");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/^Anmeldung fehlgeschlagen\. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut\.$/);
    expect(screen.queryByText(/Admin-Rechten|Betreiber/)).not.toBeInTheDocument();
  });
});

describe("LoginPage after the session ended", () => {
  const principal = { user_id: "u1", organization_id: "o1", role: "CLERK" };
  const ended = "Ihre Sitzung wurde beendet, zum Beispiel weil Ihr Zugang zurückgesetzt wurde oder die Sitzung abgelaufen ist. Bitte melden Sie sich erneut an.";

  function Gate() {
    const { session } = useAuth();
    return session ? <p>Anwendung geöffnet</p> : <LoginPage />;
  }

  async function holdASession() {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(principal)));
    const first = render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    await screen.findByText("Anwendung geöffnet");
    first.unmount();
  }

  it("says so when a browser tab that held a session is refused on the next load", async () => {
    await holdASession();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    expect(await screen.findByRole("status")).toHaveTextContent(ended);
    expect(screen.getByRole("heading", { name: "Anmelden" })).toBeInTheDocument();
    // The notice does not take the focus from the first field.
    expect(screen.getByLabelText("E-Mail")).toHaveFocus();
  });

  it("shows the plain sign-in to a visitor who never held a session", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    await screen.findByRole("heading", { name: "Anmelden" });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("drops the notice once the user signs in again", async () => {
    await holdASession();
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
      .mockResolvedValueOnce(jsonResponse(principal)));
    const user = userEvent.setup();
    render(<MemoryRouter><AuthProvider><Gate /></AuthProvider></MemoryRouter>);
    await screen.findByRole("status");
    await user.type(screen.getByLabelText("E-Mail"), "sabine@example.test");
    await user.type(screen.getByLabelText("Passwort"), "correct horse battery staple");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect(await screen.findByText("Anwendung geöffnet")).toBeInTheDocument();
  });
});
