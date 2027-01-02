/**
 * Authentication context -- holds session state derived from the backend.
 *
 * On login, the backend sets an HTTP-only cookie; the frontend stores the
 * server response in React state. On page reload, it probes the dedicated
 * session endpoint, so it never recovers roles from browser storage. The tab
 * only notes that it held a session (no role, no identity), so that a refused
 * probe can say the session ended instead of showing a plain sign-in (issue #779).
 */

import { startTransition, useCallback, useEffect, useEffectEvent, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import * as endpoints from "../api/endpoints";
import { ApiError } from "../api/client";
import { isStandaloneAuthPath } from "./publicAuthPaths";
import { AuthCtx, type AuthState } from "./useAuth";

const HELD_SESSION_KEY = "verwalino.session-held";

function noteSession(held: boolean) {
  try {
    if (held) sessionStorage.setItem(HELD_SESSION_KEY, "1");
    else sessionStorage.removeItem(HELD_SESSION_KEY);
  } catch {
    // Storage blocked: the sign-in then shows no "session ended" notice.
  }
}

/** A 401 for a tab that held a session means the session ended; any other failure does not. */
function refusedSession(err: unknown): boolean {
  if (!(err instanceof ApiError) || err.status !== 401) return false;
  try {
    return sessionStorage.getItem(HELD_SESSION_KEY) !== null;
  } catch {
    return false;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({
    loading: true,
    session: null,
  });

  // The router applies a navigation as a React transition. A session that ends sets its state in the
  // same transition: set outside, it is shown first, while the ended session's address is still current.
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const leaveEndedSession = useEffectEvent(() => {
    if (!isStandaloneAuthPath(pathname) && pathname !== "/setup") {
      navigate("/", { replace: true, state: null });
    }
  });

  // On mount: probe the backend to see if the session cookie is still valid.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const session = await endpoints.getCurrentSession();
        if (!cancelled) {
          noteSession(true);
          setState({ loading: false, session });
        }
      } catch (err) {
        // 401 means not authenticated -- that is expected.
        if (!cancelled) {
          const sessionEnded = refusedSession(err);
          startTransition(() => {
            if (sessionEnded) leaveEndedSession();
            setState({ loading: false, session: null, sessionEnded });
          });
        }
        // Rethrow unexpected errors so they surface.
        if (err instanceof ApiError && err.status !== 401) {
          console.error("Session probe failed:", err);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const loginFn = useCallback(async (email: string, password: string) => {
    const resp = await endpoints.login({ email, password });
    if (!resp.second_factor_required) noteSession(true);
    setState({ loading: false, session: resp.second_factor_required ? null : resp });
    return resp;
  }, []);

  const completeSecondFactorFn = useCallback(async (body: { pending_token: string; code?: string; recovery_code?: string }) => {
    const resp = await endpoints.completeSecondFactorLogin(body);
    // A recovery-code sign-in first tells how many codes remain; the login page
    // loads the session with reloadSession() once the user continues, like
    // "Fertig" after the enrolment. A code from the app opens the application at once.
    if (resp.recovery_codes_remaining == null) {
      noteSession(true);
      setState({ loading: false, session: resp });
    }
    return resp;
  }, []);

  const logoutFn = useCallback(async () => {
    await endpoints.logout();
    noteSession(false);
    startTransition(() => {
      navigate("/", { replace: true, state: null });
      setState({ loading: false, session: null });
    });
  }, [navigate]);

  const reloadSessionFn = useCallback(async () => {
    try {
      const session = await endpoints.getCurrentSession();
      noteSession(true);
      setState({ loading: false, session });
    } catch (err) {
      const sessionEnded = refusedSession(err);
      startTransition(() => {
        navigate("/", { replace: true, state: null });
        setState({ loading: false, session: null, sessionEnded });
      });
    }
  }, [navigate]);

  return (
    <AuthCtx.Provider
      value={{ ...state, login: loginFn, completeSecondFactor: completeSecondFactorFn, reloadSession: reloadSessionFn, logout: logoutFn }}
    >
      {children}
    </AuthCtx.Provider>
  );
}
