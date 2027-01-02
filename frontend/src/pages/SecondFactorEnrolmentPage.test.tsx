import { Profiler } from "react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { AuthCtx } from "../auth/useAuth";
import * as endpoints from "../api/endpoints";
import { SecondFactorEnrolmentPage } from "./SecondFactorEnrolmentPage";

vi.mock("qrcode", () => ({ default: { toDataURL: async () => "data:image/png;base64,qr" } }));

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

it("sends a restricted session back to the enrolment wizard after a reload", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: RequestInfo | URL) => {
    const path = typeof url === "string" ? url : url instanceof URL ? url.pathname : url.url;
    if (path === "/api/meta") return jsonResponse({ deployment_mode: "selfhost", version: "0.4.0", mail_available: false });
    if (path === "/api/setup") return jsonResponse({ required: false });
    return jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401);
  }));
  const session = {
    user_id: "u1",
    organization_id: "o1",
    role: "OWNER_ADMIN",
    second_factor_enrolment_required: true,
  };
  render(
    <MemoryRouter initialEntries={["/objekte"]}>
      <AuthCtx.Provider value={{ loading: false, session, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
        <AppRoutes />
      </AuthCtx.Provider>
    </MemoryRouter>,
  );
  // A browser reload on a deep route lands on the wizard, not on a 403-ing app.
  expect(await screen.findByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
});

it("lets a restricted session sign out from the enrolment wizard", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({ detail: "Sie sind nicht angemeldet. Bitte melden Sie sich erneut an." }, 401)));
  const logout = vi.fn().mockResolvedValue(undefined);
  const session = { user_id: "u1", organization_id: "o1", role: "OWNER_ADMIN", second_factor_enrolment_required: true };
  render(
    <MemoryRouter initialEntries={["/zweiter-faktor"]}>
      <AuthCtx.Provider value={{ loading: false, session, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout }}>
        <AppRoutes />
      </AuthCtx.Provider>
    </MemoryRouter>,
  );
  await userEvent.click(await screen.findByRole("button", { name: "Abmelden" }));
  expect(logout).toHaveBeenCalledTimes(1);
});

it("opens the sign-in at / after Abmelden instead of keeping /zweiter-faktor", async () => {
  const restricted = { user_id: "u1", organization_id: "o1", role: "OWNER_ADMIN", second_factor_enrolment_required: true };
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
    const path = typeof url === "string" ? url : url instanceof URL ? url.pathname : url.url;
    if (path === "/api/meta") return jsonResponse({ deployment_mode: "hosted", version: "0.5.0", mail_available: true });
    if (path === "/api/setup") return jsonResponse({ required: false });
    if (path === "/api/auth/logout" && init?.method === "POST") return new Response(null, { status: 204 });
    return jsonResponse(restricted);
  }));
  render(
    <MemoryRouter initialEntries={["/zweiter-faktor"]}>
      <AuthProvider><AppRoutes /></AuthProvider>
      <Where />
    </MemoryRouter>,
  );
  await userEvent.click(await screen.findByRole("button", { name: "Abmelden" }));
  expect(await screen.findByRole("heading", { name: "Anmelden" })).toBeInTheDocument();
  expect(screen.getByTestId("where")).toHaveTextContent(/^\/$/);
});

function renderWizard(reloadSession = vi.fn()) {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  vi.spyOn(endpoints, "confirmSecondFactorEnrolment").mockResolvedValue({ recovery_codes: ["AAAA-1111", "BBBB-2222"] });
  const logout = vi.fn();
  // The text of every commit, also of one that the next commit replaces at once.
  const committed: string[] = [];
  render(
    <Profiler id="wizard" onRender={() => committed.push(document.body.textContent ?? "")}>
      <MemoryRouter initialEntries={["/zweiter-faktor"]}>
        <AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession, logout }}>
          <SecondFactorEnrolmentPage />
        </AuthCtx.Provider>
      </MemoryRouter>
    </Profiler>,
  );
  return { logout, reloadSession, committed };
}

it("prescribes the factor and offers Abmelden before and while the factor is set up", async () => {
  renderWizard();
  expect(screen.getByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  expect(screen.getByText(/Richten Sie ihn jetzt ein/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Abmelden" })).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  await screen.findByLabelText("Aktueller 6-stelliger Code");
  expect(screen.getByRole("heading", { name: "Zweiten Faktor einrichten" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Abmelden" })).toBeInTheDocument();
});

it("shows the recovery codes under their own heading, without the set-up intro and without Abmelden", async () => {
  const { committed } = renderWizard();
  await userEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  await userEvent.type(await screen.findByLabelText("Aktueller 6-stelliger Code"), "123456");
  await userEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));
  expect(await screen.findByText("AAAA-1111")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Wiederherstellungscodes" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Zweiten Faktor einrichten" })).not.toBeInTheDocument();
  expect(screen.queryByText(/Richten Sie ihn jetzt ein/)).not.toBeInTheDocument();
  // Signing out here would lose the codes, which are shown only once.
  expect(screen.queryByRole("button", { name: "Abmelden" })).not.toBeInTheDocument();
  // Nor did any commit show the codes next to the set-up intro or Abmelden.
  const withCodes = committed.filter(text => text.includes("AAAA-1111"));
  expect(withCodes).not.toEqual([]);
  expect(withCodes.filter(text => text.includes("Abmelden") || text.includes("Richten Sie ihn jetzt ein"))).toEqual([]);
});

it("no longer asks to set the factor up once Fertig is pressed", async () => {
  const { reloadSession } = renderWizard();
  await userEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  await userEvent.type(await screen.findByLabelText("Aktueller 6-stelliger Code"), "123456");
  await userEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));
  await userEvent.click(await screen.findByRole("button", { name: "Fertig" }));
  expect(reloadSession).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("heading", { name: "Zweiter Faktor eingerichtet" })).toBeInTheDocument();
  expect(screen.queryByText(/Richten Sie ihn jetzt ein/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Zweiten Faktor einrichten" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Abmelden" })).not.toBeInTheDocument();
});
