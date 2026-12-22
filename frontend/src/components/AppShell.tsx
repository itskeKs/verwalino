/**
 * Shared routed work with Klar and Warm navigation layouts.
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FocusEvent, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { NavLink, useLocation } from "react-router-dom";
import { useDesignTheme } from "../design/useDesignTheme";
import { MeldungenProvider } from "./meldungen/MeldungenProvider";
import { OrganizationDeletionBanner } from "./OrganizationDeletionBanner";
import { Topbar } from "./Topbar";
import { SHORTCUTS, TODAY_MOBILE_QUERY, WARM_BAR_MIN_WIDTH } from "./navigation";
import { Sidebar } from "./Sidebar";

interface Props {
  children: ReactNode;
}

function isDesktop(media: MediaQueryList, today: boolean) {
  return today ? !media.matches : media.matches;
}

/** The frame every signed-in page sits in; the entry for the Meldungen and the list page read one answer of the server. */
export function AppShell({ children }: Props) {
  return <MeldungenProvider><AppFrame>{children}</AppFrame></MeldungenProvider>;
}

function AppFrame({ children }: Props) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const { theme } = useDesignTheme();
  const { pathname } = useLocation();
  const today = pathname === "/" || /^\/(posteingang(?:\/(?:belege\/)?[^/]+)?|offene-posten|mietkonto|mahnungen(?:\/[^/]+)?|(?:weg-)?abrechnungen(?:\/[^/]+)?)\/?$/.test(pathname) || /^\/bankkonten\/[^/]+\/umsaetze\/?$/.test(pathname);
  // Work-list pages share the Heute shell and dossier layout boundary.
  const layoutQuery = today ? TODAY_MOBILE_QUERY : theme === "warm" ? `(min-width: ${WARM_BAR_MIN_WIDTH}px)` : "(min-width: 768px)";
  const [desktop, setDesktop] = useState(() => isDesktop(window.matchMedia(layoutQuery), today));
  const toggleRef = useRef<HTMLButtonElement>(null);
  const desktopNavRef = useRef<HTMLDivElement>(null);
  const navigationHadFocus = useRef(false);
  const restoreAfterResize = useRef(false);

  const restoreNavigationFocus = useCallback(() => {
    if (isDesktop(window.matchMedia(layoutQuery), today)) {
      const navigation = desktopNavRef.current;
      const link = navigation?.querySelector<HTMLAnchorElement>('a[aria-current="page"]')
        ?? navigation?.querySelector<HTMLAnchorElement>("a");
      for (let parent = link?.closest("details"); parent; parent = parent.parentElement?.closest("details")) {
        parent.open = true;
      }
      link?.focus();
    } else {
      toggleRef.current?.focus();
    }
  }, [layoutQuery, today]);

  useEffect(() => {
    const media = window.matchMedia(layoutQuery);
    const resize = () => {
      // Remember navigation focus before the old layout is removed.
      restoreAfterResize.current = navigationHadFocus.current;
      setDesktop(isDesktop(media, today));
      setSidebarOpen(false);
    };
    if (isDesktop(media, today) !== desktop) resize();
    media.addEventListener("change", resize);
    return () => media.removeEventListener("change", resize);
  }, [layoutQuery, today, desktop]);

  useLayoutEffect(() => {
    if (restoreAfterResize.current) {
      restoreAfterResize.current = false;
      restoreNavigationFocus();
    }
  }, [desktop, restoreNavigationFocus]);

  return (
    <Dialog.Root open={!desktop && sidebarOpen} onOpenChange={setSidebarOpen}>
      <div
        className={`app-layout app-layout--${theme}`}
        data-design-theme={theme}
        data-page={today ? "today" : undefined}
        data-navigation={desktop ? "desktop" : "mobile"}
        onFocusCapture={(event: FocusEvent<HTMLElement>) => {
          navigationHadFocus.current = event.target === toggleRef.current
            || !!desktopNavRef.current?.contains(event.target)
            || !!event.target.closest("#mobile-navigation");
        }}
      >
        {desktop ? (
          <div ref={desktopNavRef} className="app-desktop-nav flex min-h-0 shrink-0">
            <Sidebar today={today} onClose={() => setSidebarOpen(false)} />
          </div>
        ) : (
          <Dialog.Portal>
            <Dialog.Overlay
              className="fixed inset-0 z-30 bg-black/40"
              onClick={(event) => {
                // The backdrop can receive a click before Radix registers its outside-pointer listener.
                if (event.button === 0 && !event.ctrlKey) setSidebarOpen(false);
              }}
            />
            <Dialog.Content
              id="mobile-navigation"
              aria-describedby={undefined}
              className="navigation-drawer fixed inset-y-0 left-0 z-40 outline-none data-[state=open]:animate-[navigation-slide-in_200ms_ease-out] data-[state=closed]:animate-[navigation-slide-out_200ms_ease-in]"
              inert={!sidebarOpen}
              onFocusCapture={(event) => {
                if (event.target instanceof HTMLAnchorElement || event.target.tagName === "SUMMARY") {
                  event.target.scrollIntoView({ block: "nearest" });
                }
              }}
              onCloseAutoFocus={(event) => {
                event.preventDefault();
                restoreNavigationFocus();
              }}
            >
              <Dialog.Title className="sr-only">Navigation</Dialog.Title>
              <Sidebar
                today={today}
                onClose={() => setSidebarOpen(false)}
                closeControl={(
                  <Dialog.Close
                    aria-label="Navigation schließen"
                    className="navigation-close"
                  >
                    <X className="h-4 w-4" />
                  </Dialog.Close>
                )}
              />
            </Dialog.Content>
          </Dialog.Portal>
        )}

        <div className="app-workspace">
          <Topbar
            onToggleSidebar={() => setSidebarOpen((o) => !o)}
            navigationOpen={sidebarOpen && !desktop}
            navigationButtonRef={toggleRef}
          />
          <nav className="mobile-shortcuts" aria-label="Schnellnavigation">
            {SHORTCUTS.map(({ to, end, label, shortcutIcon: Icon }) => (
              <NavLink key={to} to={to} end={end}><Icon aria-hidden="true" />{label}</NavLink>
            ))}
          </nav>
          <main className="app-main">
            <div className="app-page"><OrganizationDeletionBanner />{children}</div>
          </main>
        </div>
      </div>
    </Dialog.Root>
  );
}
