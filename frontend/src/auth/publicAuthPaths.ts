/** These standalone public flows remain reachable even with a signed-in session. */
export function isStandaloneAuthPath(pathname: string): boolean {
  return pathname === "/signup" ||
    pathname === "/signup/confirm" ||
    pathname === "/passwort-vergessen" ||
    pathname === "/passwort-zuruecksetzen" ||
    pathname === "/einladung";
}
