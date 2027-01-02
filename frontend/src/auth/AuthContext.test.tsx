import { useLayoutEffect } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, useLocation } from "react-router-dom";
import { AuthProvider } from "./AuthContext";
import { useAuth } from "./useAuth";

const session = {
  user_id: "user-1",
  organization_id: "org-1",
  role: "admin",
};

function SessionProbe() {
  const { loading, session: currentSession, login, logout } = useAuth();

  return (
    <>
      <span>{loading ? "loading" : currentSession?.role ?? "anonymous"}</span>
      <button onClick={() => login("alpha@example.test", "correct horse battery staple")}>login</button>
      <button onClick={() => logout()}>logout</button>
    </>
  );
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("AuthProvider", () => {
  it("loads the authenticated principal from the session endpoint", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(session)));

    render(
      <MemoryRouter><AuthProvider>
        <SessionProbe />
      </AuthProvider></MemoryRouter>,
    );

    await screen.findByText("admin");
    expect(fetch).toHaveBeenCalledWith(
      "/api/auth/session",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("handles an unauthenticated session probe without logging an error", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401)));

    render(
      <MemoryRouter><AuthProvider>
        <SessionProbe />
      </AuthProvider></MemoryRouter>,
    );

    await screen.findByText("anonymous");
    expect(consoleError).not.toHaveBeenCalled();
  });

  it("keeps the login response only in memory and clears it after logout", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(jsonResponse({ detail: "Anmeldung fehlgeschlagen. Bitte prüfen Sie Ihre Eingaben oder versuchen Sie es später erneut." }, 401))
        .mockResolvedValueOnce(jsonResponse(session))
        .mockResolvedValueOnce(new Response(null, { status: 204 })),
    );

    render(
      <MemoryRouter><AuthProvider>
        <SessionProbe />
      </AuthProvider></MemoryRouter>,
    );

    await screen.findByText("anonymous");
    await screen.getByRole("button", { name: "login" }).click();
    await screen.findByText("admin");
    expect(sessionStorage.getItem("hv_session")).toBeNull();
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      "/api/auth/login",
      expect.objectContaining({
        method: "POST",
        credentials: "include",
        body: JSON.stringify({
          email: "alpha@example.test",
          password: "correct horse battery staple",
        }),
      }),
    );

    await screen.getByRole("button", { name: "logout" }).click();
    await waitFor(() => expect(screen.getByText("anonymous")).toBeInTheDocument());
    expect(fetch).toHaveBeenLastCalledWith(
      "/api/auth/logout",
      expect.objectContaining({ method: "POST", credentials: "include" }),
    );
  });

  it("keeps the session out of the context after a recovery code until it is reloaded", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401))
        .mockResolvedValueOnce(jsonResponse({ ...session, recovery_codes_remaining: 9 }))
        .mockResolvedValueOnce(jsonResponse({ ...session, second_factor_enrolment_required: false }))
        .mockResolvedValueOnce(jsonResponse({ ...session, role: "clerk" })),
    );
    function SecondStepProbe() {
      const { loading, session: current, completeSecondFactor, reloadSession } = useAuth();
      return (
        <>
          <span>{loading ? "loading" : current?.role ?? "anonymous"}</span>
          <button onClick={() => completeSecondFactor({ pending_token: "pt", recovery_code: "ABCD-EFGH" })}>recovery</button>
          <button onClick={() => completeSecondFactor({ pending_token: "pt", code: "123456" })}>code</button>
          <button onClick={() => reloadSession()}>reload</button>
        </>
      );
    }
    render(<MemoryRouter><AuthProvider><SecondStepProbe /></AuthProvider></MemoryRouter>);
    await screen.findByText("anonymous");

    await screen.getByRole("button", { name: "recovery" }).click();
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(screen.getByText("anonymous")).toBeInTheDocument();

    await screen.getByRole("button", { name: "code" }).click();
    await screen.findByText("admin");
    await screen.getByRole("button", { name: "reload" }).click();
    await screen.findByText("clerk");
  });
});

describe("AuthProvider: a session that ended", () => {
  // Every state the provider put on screen, with the address it was shown at.
  let shown: string[];
  beforeEach(() => { shown = []; });
  afterEach(() => vi.restoreAllMocks());

  const principal = { user_id: "user-1", organization_id: "org-1", role: "admin" };

  function Ended() {
    const location = useLocation();
    const { loading, session: current, sessionEnded, logout, reloadSession } = useAuth();
    const status = loading ? "loading" : current ? "signed in" : sessionEnded ? "ended" : "anonymous";
    const address = location.pathname + location.search;
    useLayoutEffect(() => { shown.push(`${status} at ${address}`); }, [status, address]);
    return (
      <>
        <span>{status}</span>
        <output data-testid="address">{address}</output>
        <output data-testid="state">{JSON.stringify(location.state)}</output>
        <button onClick={() => logout()}>logout</button>
        <button onClick={() => reloadSession()}>reload</button>
      </>
    );
  }

  function renderEnded() {
    return render(<MemoryRouter initialEntries={[{
      pathname: "/personen", search: "?filter=example", state: { listSearch: "previous" },
    }]}><AuthProvider><Ended /></AuthProvider></MemoryRouter>);
  }

  async function holdASession() {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(principal)));
    const view = renderEnded();
    await screen.findByText("signed in");
    return view;
  }

  it("reports an ended session when a tab that held one is refused with 401", async () => {
    (await holdASession()).unmount();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    renderEnded();
    await screen.findByText("ended");
    expect(screen.getByTestId("address").textContent).toBe("/");
    expect(screen.getByTestId("state").textContent).toBe("null");
    expect(shown.filter(entry => entry.startsWith("ended"))).toEqual(["ended at /"]);
  });

  it("reports an ended session when reloading the session is refused with 401", async () => {
    await holdASession();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    screen.getByRole("button", { name: "reload" }).click();
    await screen.findByText("ended");
    expect(screen.getByTestId("address").textContent).toBe("/");
    expect(screen.getByTestId("state").textContent).toBe("null");
    expect(shown.filter(entry => entry.startsWith("ended"))).toEqual(["ended at /"]);
  });

  it("reports nothing after the user's own Abmelden", async () => {
    const first = await holdASession();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(new Response(null, { status: 204 })));
    screen.getByRole("button", { name: "logout" }).click();
    await screen.findByText("anonymous");
    expect(screen.getByTestId("address").textContent).toBe("/");
    expect(screen.getByTestId("state").textContent).toBe("null");
    expect(shown.filter(entry => entry.startsWith("anonymous"))).toEqual(["anonymous at /"]);
    first.unmount();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    renderEnded();
    await screen.findByText("anonymous");
  });

  it.each(["/passwort-zuruecksetzen", "/einladung", "/signup/confirm"])("preserves the public link %s even after a held session expires", async path => {
    (await holdASession()).unmount();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    render(<MemoryRouter initialEntries={[path + "?token=example"]}><AuthProvider><Ended /></AuthProvider></MemoryRouter>);
    await screen.findByText("ended");
    expect(screen.getByTestId("address").textContent).toBe(path + "?token=example");
  });

  it("does not call a failed probe an ended session", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    (await holdASession()).unmount();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Interner Fehler" }, 500)));
    renderEnded();
    await screen.findByText("anonymous");
  });

  it("keeps working without browser storage", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
    renderEnded();
    await screen.findByText("anonymous");
  });
});
