/**
 * Grouped navigation shared by the desktop bar and mobile drawer.
 * Admin-only links appear only for OWNER_ADMIN.
 */

import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { ChevronDown } from "lucide-react";
import { useAuth } from "../auth/useAuth";
import { GROUPS, PRIMARY_PATHS, type NavItem } from "./navigation";

interface Props {
  onClose: () => void;
  closeControl?: ReactNode;
}

export function Sidebar({ onClose, closeControl }: Props) {
  const { session } = useAuth();
  const isAdmin = session?.role === "OWNER_ADMIN";
  return (
    <aside className="app-sidebar">
      <div className="app-brand">
        Verwalino
        {closeControl}
      </div>
      <NavigationLinks isAdmin={isAdmin} mobile={!!closeControl} onClose={onClose} />
    </aside>
  );
}

function NavigationLinks({ isAdmin, mobile, onClose }: { isAdmin: boolean; mobile: boolean; onClose: () => void }) {
  const { pathname } = useLocation();
  const groups = GROUPS.filter(group => !group.adminOnly || isAdmin);
  const allItems = groups.flatMap(group => group.items);
  const primary = PRIMARY_PATHS.flatMap(path => allItems.filter(item => item.to === path));
  const secondaryGroups = groups.map(group => ({
    ...group,
    items: group.items.filter(item => !PRIMARY_PATHS.includes(item.to)),
  })).filter(group => group.items.length > 0);
  const activeGroup = secondaryGroups.find(group => group.items.some(item => isCurrentPath(pathname, item.to)));
  // In the bar the page's entry is hidden in the closed menu, so the summary carries the mark; the drawer opens the group.
  const marked = !mobile && !!activeGroup;
  const link = (item: NavItem) => (
    <NavLink key={item.to} to={item.to} end={item.end} onClick={onClose} className="app-nav-link">
      <item.icon className="navigation-icon" aria-hidden="true" />
      <span>{item.label}</span>
    </NavLink>
  );

  return (
    <nav className="app-navigation" aria-label="Hauptnavigation">
      <div className="primary-navigation">{primary.map(link)}</div>
      <details className="navigation-more" key={pathname} open={mobile && !!activeGroup}
        onKeyDown={event => {
          const disclosure = event.currentTarget;
          if (!mobile && event.key === "Escape" && disclosure.open) {
            event.preventDefault();
            disclosure.open = false;
            disclosure.querySelector("summary")?.focus();
          }
        }}>
        <summary className={marked ? "navigation-summary app-nav-link active" : "navigation-summary"} aria-current={marked || undefined}>Weitere Bereiche<ChevronDown aria-hidden="true" /></summary>
        <div className="navigation-groups">
          {secondaryGroups.map(group => (
            <details className="navigation-group" key={group.label} open={group === activeGroup}>
              <summary className="navigation-summary">{group.label}<ChevronDown aria-hidden="true" /></summary>
              <div>{group.items.map(link)}</div>
            </details>
          ))}
        </div>
      </details>
    </nav>
  );
}

function isCurrentPath(pathname: string, path: string) {
  return pathname === path || pathname.startsWith(path + "/");
}
