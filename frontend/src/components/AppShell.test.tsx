import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import * as endpoints from "../api/endpoints";
import { DesignThemeCtx } from "../design/useDesignTheme";
import type { DesignTheme } from "../api/types";
import { AppShell } from "./AppShell";
import { TODAY_BAR_MIN_WIDTH } from "./navigation";
import routes from "../App.tsx?raw";


vi.mock("./OrganizationDeletionBanner", () => ({ OrganizationDeletionBanner: () => null }));

beforeEach(() => {
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
});

function shell(desktop = false, path = "/", theme: DesignTheme = "klar") {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  let query = "";
  const media = {
    get matches() { return query.startsWith("not all and") ? !desktop : desktop; },
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.delete(listener),
  };
  vi.stubGlobal("matchMedia", vi.fn((value: string) => { query = value; return media; }));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <DesignThemeCtx.Provider value={{ theme, loading: false, loaded: true, saving: false, error: null, reload: () => {}, save: async () => false }}>
      <MemoryRouter initialEntries={[path]}><AppShell><button>Page action</button></AppShell></MemoryRouter>
    </DesignThemeCtx.Provider>
  </AuthCtx.Provider>);
  return (nextDesktop: boolean) => act(() => {
    desktop = nextDesktop;
    listeners.forEach(listener => listener({ matches: media.matches } as MediaQueryListEvent));
  });
}

it("keeps closed mobile navigation out of the accessibility tree and tab order", async () => {
  shell();
  expect(screen.queryByRole("navigation", { name: "Hauptnavigation" })).not.toBeInTheDocument();
  await userEvent.tab();
  expect(screen.getByRole("button", { name: "Navigation umschalten" })).toHaveFocus();
});

it("opens a named mobile dialog and restores toggle focus after Escape and route selection", async () => {
  shell();
  const user = userEvent.setup();
  const toggle = screen.getByRole("button", { name: "Navigation umschalten" });
  await user.tab();
  await user.keyboard("{Enter}");
  expect(screen.getByRole("dialog", { name: "Navigation" })).toBeInTheDocument();
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByRole("button", { name: "Navigation schließen" })).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(toggle).toHaveFocus();
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await user.keyboard("{Enter}");
  await user.click(within(screen.getByRole("dialog", { name: "Navigation" })).getByRole("link", { name: "Bestand" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(toggle).toHaveFocus();
});

it("dismisses an immediate backdrop click before outside pointer handling is registered", async () => {
  shell();
  const toggle = screen.getByRole("button", { name: "Navigation umschalten" });
  toggle.focus();
  fireEvent.click(toggle);
  const dialog = screen.getByRole("dialog", { name: "Navigation" });
  // The decorative backdrop is rendered immediately before the dialog in the portal.
  const backdrop = dialog.previousElementSibling!;
  expect(backdrop).toHaveAttribute("data-state", "open");

  // Keep the opening and pointer interaction in one turn: Radix defers its document listener.
  fireEvent.click(backdrop, { button: 0, ctrlKey: true });
  expect(dialog).toBeInTheDocument();
  fireEvent.pointerDown(backdrop, { button: 0 });
  fireEvent.pointerUp(backdrop, { button: 0 });
  fireEvent.click(backdrop, { button: 0 });

  expect(screen.queryByRole("dialog", { name: "Navigation" })).not.toBeInTheDocument();
  await waitFor(() => expect(toggle).toHaveFocus());
});

const paths = [...new Set(Array.from(routes.matchAll(/path="([^"]+)"/g), match =>
  match[1].replace(/:\w+/g, "example").replace("*", "/unknown")))];

it.each(paths)("uses the same frame at both widths and both stored preferences on %s", path => {
  vi.spyOn(endpoints, "listMeldungen").mockResolvedValue({ items: [] });
  expect(TODAY_BAR_MIN_WIDTH).toBe(900);
  for (const theme of ["klar", "warm"] as const) {
    for (const width of [1280, 360]) {
      const desktop = width >= 900;
      shell(desktop, path, theme);
      expect(document.querySelectorAll(".app-topbar")).toHaveLength(1);
      expect(document.querySelector(".app-layout")).toHaveAttribute("data-navigation", desktop ? "desktop" : "mobile");
      expect(document.querySelector(".app-layout")).toHaveAttribute("data-design-theme", theme);
      expect(document.querySelectorAll(".app-desktop-nav")).toHaveLength(desktop ? 1 : 0);
      if (!desktop) expect(document.querySelector(".app-menu-button")).toBeInTheDocument();
      expect(new Set(vi.mocked(window.matchMedia).mock.calls.map(([query]) => query)))
        .toEqual(new Set(["not all and (min-width: 900px)"]));
      expect(document.querySelector("[data-page], .mobile-shortcuts, [aria-label='Schnellnavigation']")).toBeNull();
      cleanup();
    }
  }
});

it("keeps desktop navigation outside a modal dialog", () => {
  shell(true);
  expect(within(screen.getByRole("navigation", { name: "Hauptnavigation" })).getByRole("link", { name: "Heute" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("restores navigation focus after the closed toggle becomes hidden at the desktop breakpoint", async () => {
  const resize = shell();
  await userEvent.tab();
  const toggle = screen.getByRole("button", { name: "Navigation umschalten" });
  expect(toggle).toHaveFocus();
  // Browsers blur a display:none toggle before dispatching the media change.
  toggle.blur();
  resize(true);
  expect(within(screen.getByRole("navigation", { name: "Hauptnavigation" })).getByRole("link", { name: "Heute" })).toHaveFocus();
});

it("keeps page control focus when navigation changes at the desktop breakpoint", async () => {
  const resize = shell();
  const action = screen.getByRole("button", { name: "Page action" });
  await userEvent.click(action);
  resize(true);
  expect(action).toHaveFocus();
});

it.each([true, false])("offers the Meldungen with their count in the top bar of every page (desktop: %s)", async desktop => {
  vi.spyOn(endpoints, "listMeldungen").mockResolvedValue({ items: [{
    kind: "DECLARATION_IMPORT", id: "import-1", title: "Teilungserklärung einlesen", subject: "Lindenallee 12", state: "RUNNING",
    state_label: "Läuft: Angaben auslesen", at: "2026-11-23T13:05:00Z", target: "/teilungserklaerung/import/import-1", stage: null,
  }] });
  shell(desktop);

  const entry = await screen.findByRole("link", { name: "Meldungen, 1 offen" });
  expect(entry).toHaveAttribute("href", "/meldungen");
  expect(within(screen.getByRole("banner")).getByRole("link", { name: "Meldungen, 1 offen" })).toBe(entry);
});

const PRIMARY_LABELS = ["Heute", "Posteingang", "Bestand", "Zahlungen", "Abrechnungen", "Versammlungen", "Briefe"];
const labels = (container: HTMLElement) => Array.from(container.querySelectorAll("a")).map(link => link.textContent);

it.each(["/", "/aufgaben", "/objekte"])("reads the desktop bar and the drawer from one table on %s", async path => {
  shell(true, path);
  const bar = screen.getByRole("navigation", { name: "Hauptnavigation" });
  expect(labels(bar.querySelector(".primary-navigation")!)).toEqual(PRIMARY_LABELS);
  expect(within(bar).queryByRole("link", { name: "Objekte" })).not.toBeInTheDocument();
  expect(within(bar).queryByRole("link", { name: "Betriebskosten" })).not.toBeInTheDocument();
  cleanup();

  shell(false, path);
  await userEvent.click(screen.getByRole("button", { name: "Navigation umschalten" }));
  const drawer = screen.getByRole("dialog", { name: "Navigation" });
  expect(labels(drawer.querySelector(".primary-navigation")!)).toEqual(PRIMARY_LABELS);
  expect(within(drawer).queryByRole("link", { name: "Objekte" })).not.toBeInTheDocument();
  expect(within(drawer).queryByRole("link", { name: "Betriebskosten" })).not.toBeInTheDocument();
  await userEvent.keyboard("{Escape}");
});


// jsdom does not implement the visibility of the content slot of closed native details.
function emulateDetailsVisibility() {
  render(<style>{"details:not([open]) > :not(summary) { display: none; }"}</style>);
}

it.each([
  ["klar", true, "/bankkonten/a/umsaetze"],
  ["klar", false, "/bankkonten/a/umsaetze/"],
  ["warm", true, "/bankkonten/a/umsaetze/"],
  ["warm", false, "/bankkonten/a/umsaetze"],
] as const)("opens the active group only in the drawer on the bank work page (%s, desktop: %s, %s)", async (theme, desktop, path) => {
  emulateDetailsVisibility();
  shell(desktop, path, theme);
  const user = userEvent.setup();
  const toggle = screen.getByRole("button", { name: "Navigation umschalten" });
  if (!desktop) await user.click(toggle);
  const nav = screen.getByRole("navigation", { name: "Hauptnavigation" });
  const summary = within(nav).getByText("Weitere Bereiche");
  const disclosure = summary.closest("details")!;
  if (!desktop) {
    expect(disclosure.open).toBe(true);
    await user.click(summary);
  }
  expect(disclosure.open).toBe(false);
  expect(within(nav).queryByRole("link", { name: "Bankkonten" })).not.toBeInTheDocument();
  summary.focus();
  await user.tab();
  expect(disclosure.contains(document.activeElement)).toBe(false);

  await user.click(summary);
  expect(disclosure.open).toBe(true);
  const bank = within(nav).getByRole("link", { name: "Bankkonten" });
  expect(bank).toBeVisible();
  await user.click(summary);
  expect(disclosure.open).toBe(false);
  expect(bank).not.toBeVisible();
  await user.click(summary);
  bank.closest("details")!.querySelector("summary")!.focus();
  await user.tab();
  expect(bank).toHaveFocus();
  await user.keyboard("{Escape}");
  if (desktop) {
    expect(disclosure.open).toBe(false);
    expect(summary).toHaveFocus();
  } else {
    expect(screen.queryByRole("dialog", { name: "Navigation" })).not.toBeInTheDocument();
    expect(toggle).toHaveFocus();
    await user.click(toggle);
  }
  const reopenedNav = screen.getByRole("navigation", { name: "Hauptnavigation" });
  const reopenedSummary = within(reopenedNav).getByText("Weitere Bereiche");
  expect(reopenedSummary.closest("details")!.open).toBe(!desktop);
  await user.click(within(reopenedNav).getByRole("link", { name: "Heute" }));
  if (!desktop) await user.click(toggle);
  const todayNav = screen.getByRole("navigation", { name: "Hauptnavigation" });
  expect(within(todayNav).getByText("Weitere Bereiche").closest("details")!.open).toBe(false);
  expect(within(todayNav).queryByRole("link", { name: "Bankkonten" })).not.toBeInTheDocument();
});

it("closes Heute's desktop disclosure on Escape and returns focus to its summary", async () => {
  shell(true);
  const user = userEvent.setup();
  const summary = screen.getByText("Weitere Bereiche");
  await user.click(summary);
  expect(summary.closest("details")!.open).toBe(true);
  await user.keyboard("{Escape}");
  expect(summary.closest("details")!.open).toBe(false);
  expect(summary).toHaveFocus();
});
