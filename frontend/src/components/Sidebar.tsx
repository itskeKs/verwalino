/**
 * Grouped navigation shared by Klar, Warm and the accessible mobile menu.
 * Admin-only links appear only for OWNER_ADMIN.
 */

import type { ReactNode } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { House, ChevronDown } from "lucide-react";
import { useAuth } from "../auth/useAuth";
import { useDesignTheme } from "../design/useDesignTheme";
import { GROUPS, PRIMARY_PATHS, type NavItem } from "./navigation";

interface Props {
  onClose: () => void;
  closeControl?: ReactNode;
  today?: boolean;
}

export function Sidebar({ onClose, closeControl, today = false }: Props) {
  const { session } = useAuth();
  const isAdmin = session?.role === "OWNER_ADMIN";
  return (
    <aside className="app-sidebar">
      <div className="app-brand">
        <span><House aria-hidden="true" /></span>verwalino
        {closeControl}
      </div>
      <NavigationLinks isAdmin={isAdmin} mobile={!!closeControl} today={today} onClose={onClose} />
    </aside>
  );
}

function NavigationLinks({ isAdmin, mobile, today, onClose }: { isAdmin: boolean; mobile: boolean; today: boolean; onClose: () => void }) {
  const { pathname } = useLocation();
  const { theme } = useDesignTheme();
  const groups = GROUPS.filter(group => !group.adminOnly || isAdmin);
  const allItems = groups.flatMap(group => group.items);
  const primary = PRIMARY_PATHS.flatMap(path => allItems.filter(item => item.to === path));
  const secondaryGroups = groups.map(group => ({
    ...group,
    items: group.items.filter(item => !PRIMARY_PATHS.includes(item.to)),
  })).filter(group => group.items.length > 0);
  const activeGroup = secondaryGroups.find(group => group.items.some(item => isCurrentPath(pathname, item.to)));
  const link = (item: NavItem) => (
    <NavLink key={item.to} to={item.to} end={item.end} onClick={onClose} className="app-nav-link">
      <item.icon aria-hidden="true" />
      <span>{item.label}</span>
    </NavLink>
  );

  return (
    <nav className="app-navigation" aria-label="Hauptnavigation">
      <div className="primary-navigation">{primary.map(link)}</div>
      <details className="navigation-more" key={pathname} open={!today && (mobile || theme === "klar") && !!activeGroup}
        onKeyDown={event => {
          const disclosure = event.currentTarget;
          if (today && !mobile && event.key === "Escape" && disclosure.open) {
            event.preventDefault();
            disclosure.open = false;
            disclosure.querySelector("summary")?.focus();
          }
        }}>
        <summary>Weitere Bereiche<ChevronDown aria-hidden="true" /></summary>
        <div className="navigation-groups">
          {secondaryGroups.map(group => (
            <details className="navigation-group" key={group.label} open={group === activeGroup}>
              <summary>{group.label}<ChevronDown aria-hidden="true" /></summary>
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
