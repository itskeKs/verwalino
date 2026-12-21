/**
 * The navigation table: one source for the labels, the primary links and the phone shortcuts.
 * The desktop bar, the drawer (both in `Sidebar.tsx`) and the shortcut row (`AppShell.tsx`) read
 * it on every page; a label or a primary link changes here and nowhere else.
 */

import {
  LayoutDashboard,
  CalendarClock,
  Briefcase,
  Building2,
  Users,
  ReceiptText,
  FileText,
  Calculator,
  ClipboardList,
  FileSpreadsheet,
  Landmark,
  Vote,
  Gavel,
  Wallet,
  ArrowLeftRight,
  BookOpenText,
  CircleAlert,
  BellRing,
  UserCog,
  KeyRound,
  Settings,
  Inbox,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  /** Set on the entries of the phone shortcut row; its icon there. */
  shortcutIcon?: LucideIcon;
}

export interface NavGroup {
  label: string;
  items: NavItem[];
  adminOnly?: boolean;
}

/** The label of an entry is its link text everywhere; the page it opens keeps its own title. */
export const GROUPS: NavGroup[] = [
  {
    label: "Übersicht",
    items: [
      { to: "/", label: "Heute", icon: LayoutDashboard, end: true, shortcutIcon: LayoutDashboard },
      { to: "/aufgaben", label: "Aufgaben", icon: ClipboardList },
      { to: "/briefe", label: "Briefe", icon: FileText },
      { to: "/fristen", label: "Fristenmonitor", icon: CalendarClock },
      { to: "/berichte", label: "Berichte", icon: FileSpreadsheet },
      { to: "/mandate", label: "Mandate", icon: Briefcase },
    ],
  },
  {
    label: "Stammdaten",
    items: [
      { to: "/objekte", label: "Bestand", icon: Building2, shortcutIcon: Building2 },
      { to: "/personen", label: "Personen", icon: Users },
    ],
  },
  {
    label: "Kosten & Belege",
    items: [
      { to: "/kosten", label: "Kostenpositionen", icon: ReceiptText },
      { to: "/belege", label: "Belege", icon: FileText },
      { to: "/posteingang", label: "Posteingang", icon: FileText, shortcutIcon: Inbox },
      { to: "/klaerungsfaelle", label: "Klärungsfälle", icon: FileText },
    ],
  },
  {
    label: "Abrechnungen",
    items: [{ to: "/abrechnungen", label: "Abrechnungen", icon: Calculator }],
  },
  {
    label: "WEG",
    items: [
      { to: "/sonderumlagen", label: "Sonderumlagen", icon: Landmark },
      { to: "/wirtschaftsplaene", label: "Wirtschaftspläne", icon: ClipboardList },
      { to: "/weg-abrechnungen", label: "WEG-Abrechnungen", icon: FileSpreadsheet },
      { to: "/vermoegensberichte", label: "Vermögensberichte", icon: Landmark },
    ],
  },
  {
    label: "Versammlungen",
    items: [
      { to: "/versammlungen", label: "Versammlungen", icon: Vote },
      { to: "/beschluss-sammlung", label: "Beschluss-Sammlung", icon: Gavel },
    ],
  },
  {
    label: "Zahlungen",
    items: [
      { to: "/bankkonten", label: "Bankkonten", icon: Wallet },
      { to: "/zahlungen", label: "Zahlungen", icon: ArrowLeftRight },
      { to: "/mietkonto", label: "Mietkonto", icon: BookOpenText },
      { to: "/kautionen", label: "Kautionen", icon: Wallet },
      { to: "/offene-posten", label: "Offene Posten", icon: CircleAlert },
      { to: "/mahnungen", label: "Mahnungen", icon: BellRing },
    ],
  },
  {
    label: "Verwaltung",
    adminOnly: true,
    items: [{ to: "/users", label: "Benutzer", icon: UserCog }],
  },
  {
    label: "Persönlich",
    items: [{ to: "/einstellungen", label: "Einstellungen", icon: Settings }],
  },
  {
    label: "Erweitert",
    adminOnly: true,
    items: [
      { to: "/altquellen", label: "Altquellen", icon: FileText },
      { to: "/berechtigungen", label: "Berechtigungen", icon: KeyRound },
      { to: "/seitenauszuege", label: "Seitenauszüge", icon: FileText },
    ],
  },
];

/** The primary links, in this order, outside "Weitere Bereiche" on every page. All sit in groups every role sees. */
export const PRIMARY_PATHS = ["/", "/posteingang", "/objekte", "/zahlungen", "/abrechnungen", "/versammlungen", "/briefe"];

/**
 * The viewport width from which Warm shows its navigation as a bar and not as the drawer: the brand, the seven
 * primary links and “Weitere Bereiche” need about 1040 px in Inter at 1024 px and about 1055 px at this width (the
 * row is styled in `index.css`), so 1024 px is too narrow. Below it the drawer opens from the menu button.
 */
export const WARM_BAR_MIN_WIDTH = 1100;

/** Heute shares this boundary for the navigation bar and the side-by-side file. */
export const TODAY_BAR_MIN_WIDTH = 900;
export const TODAY_MOBILE_QUERY = `not all and (min-width: ${TODAY_BAR_MIN_WIDTH}px)`;

export function subscribeToWorkLayout(callback: () => void) {
  const media = window.matchMedia?.(TODAY_MOBILE_QUERY);
  media?.addEventListener("change", callback);
  return () => media?.removeEventListener("change", callback);
}

export function isWorkLayoutMobile() {
  return window.matchMedia?.(TODAY_MOBILE_QUERY).matches ?? false;
}

/** The phone shortcut row: the entries with a `shortcutIcon`, in the order of `GROUPS`. */
export const SHORTCUTS = GROUPS.flatMap(group => group.items)
  .filter((item): item is NavItem & { shortcutIcon: LucideIcon } => !!item.shortcutIcon);
