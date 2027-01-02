import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { Sidebar } from "./Sidebar";

afterEach(cleanup);
it("groups permissions under one active admin entry", () => {
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "OWNER_ADMIN" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/berechtigungen/bestand"]}><Sidebar onClose={vi.fn()} /></MemoryRouter>
  </AuthCtx.Provider>);
  expect(screen.getAllByRole("link", { name: "Berechtigungen" })).toHaveLength(1);
  expect(screen.getByRole("link", { name: "Berechtigungen" })).toHaveAttribute("aria-current", "page");
  for (const name of ["Quellenfreigaben", "Freigaben vorbereiten", "Mahnquarantäne", "Mandatsquarantäne", "Kontaktdaten-Rechte", "Gebäudedaten-Rechte"]) {
    expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
  }
  expect(screen.getByRole("link", { name: "Altquellen" })).toHaveAttribute("href", "/altquellen");
  expect(screen.getByRole("link", { name: "Seitenauszüge" })).toHaveAttribute("href", "/seitenauszuege");
});
it.each(["READ_ONLY", "CLERK", "OWNER_ADMIN"])("shows the active Berichte navigation link for %s", role => {
  const onClose = vi.fn();
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/berichte"]}><Sidebar onClose={onClose} /></MemoryRouter>
  </AuthCtx.Provider>);
  const link = screen.getByRole("link", { name: "Berichte" });
  expect(link).toHaveAttribute("href", "/berichte"); expect(link).toHaveAttribute("aria-current", "page");
  fireEvent.click(link); expect(onClose).toHaveBeenCalledTimes(1);
});

it.each(["READ_ONLY", "CLERK", "OWNER_ADMIN"])("shows active Aufgaben navigation for %s", role => {
  const onClose = vi.fn();
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/aufgaben"]}><Sidebar onClose={onClose} /></MemoryRouter></AuthCtx.Provider>);
  const link = screen.getByRole("link", { name: "Aufgaben" });
  expect(link).toHaveAttribute("href", "/aufgaben"); expect(link).toHaveAttribute("aria-current", "page");
  fireEvent.click(link); expect(onClose).toHaveBeenCalledOnce();
});

const PRIMARY_LABELS = ["Heute", "Posteingang", "Bestand", "Zahlungen", "Abrechnungen", "Versammlungen", "Briefe"];
const PRIMARY_HREFS = ["/", "/posteingang", "/objekte", "/zahlungen", "/abrechnungen", "/versammlungen", "/briefe"];

function renderSidebar(path: string, role = "OWNER_ADMIN", drawer = false) {
  return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={[path]}><Sidebar onClose={vi.fn()} closeControl={drawer ? <button>Schließen</button> : undefined} /></MemoryRouter>
  </AuthCtx.Provider>);
}

function primaryLinks(container: HTMLElement) {
  return Array.from(container.querySelectorAll<HTMLAnchorElement>(".primary-navigation a"));
}

it.each(["/", "/aufgaben", "/objekte", "/abrechnungen", "/bankkonten", "/berechtigungen"])("shows the same seven primary links with the design's labels on %s", path => {
  const { container } = renderSidebar(path);
  const links = primaryLinks(container);
  expect(links.map(link => link.textContent)).toEqual(PRIMARY_LABELS);
  expect(links.map(link => link.getAttribute("href"))).toEqual(PRIMARY_HREFS);
});

it("reads the drawer from the same table as the desktop bar", () => {
  const desktop = renderSidebar("/aufgaben");
  const desktopLabels = primaryLinks(desktop.container).map(link => link.textContent);
  cleanup();
  const drawer = renderSidebar("/aufgaben", "OWNER_ADMIN", true);
  expect(primaryLinks(drawer.container).map(link => link.textContent)).toEqual(desktopLabels);
  expect(desktopLabels).toEqual(PRIMARY_LABELS);
});

it("names the entries Bestand and Abrechnungen, never Objekte or Betriebskosten, outside Heute", () => {
  renderSidebar("/aufgaben");
  const navigation = screen.getByRole("navigation", { name: "Hauptnavigation" });
  expect(within(navigation).getByRole("link", { name: "Bestand" })).toHaveAttribute("href", "/objekte");
  expect(within(navigation).getByRole("link", { name: "Abrechnungen" })).toHaveAttribute("href", "/abrechnungen");
  expect(within(navigation).queryByRole("link", { name: "Objekte" })).not.toBeInTheDocument();
  expect(within(navigation).queryByRole("link", { name: "Betriebskosten" })).not.toBeInTheDocument();
});

it("moves no primary link into the secondary groups and keeps every other entry there", () => {
  const { container } = renderSidebar("/aufgaben");
  const secondary = Array.from(container.querySelectorAll<HTMLAnchorElement>(".navigation-group a")).map(link => link.getAttribute("href"));
  for (const href of PRIMARY_HREFS) expect(secondary).not.toContain(href);
  for (const href of ["/aufgaben", "/fristen", "/personen", "/bankkonten", "/beschluss-sammlung", "/einstellungen", "/users"]) expect(secondary).toContain(href);
});

it.each(["READ_ONLY", "CLERK"])("keeps the admin-only links hidden for %s while showing the seven primary links", role => {
  const { container } = renderSidebar("/aufgaben", role);
  expect(primaryLinks(container).map(link => link.textContent)).toEqual(PRIMARY_LABELS);
  for (const name of ["Benutzer", "Altquellen", "Berechtigungen", "Seitenauszüge"]) {
    expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
  }
});

it("keeps the active secondary group open on its page", () => {
  renderSidebar("/aufgaben");
  expect(screen.getByRole("link", { name: "Aufgaben" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Aufgaben" }).closest("details.navigation-group")).toHaveAttribute("open");
});

it.each(["/personen", "/bankkonten", "/fristen", "/personen/p1"])("marks Weitere Bereiche for %s, whose entry is not in the bar", path => {
  const { container } = renderSidebar(path);
  const summary = container.querySelector(".navigation-more > summary")!;
  expect(summary).toHaveAttribute("aria-current", "true");
  expect(summary).toHaveClass("app-nav-link", "active");
});

it.each(["/", "/objekte", "/zahlungen", "/nirgends"])("leaves Weitere Bereiche unmarked for %s", path => {
  const { container } = renderSidebar(path);
  const summary = container.querySelector(".navigation-more > summary")!;
  expect(summary).not.toHaveAttribute("aria-current");
  expect(summary).not.toHaveClass("active");
});

it("does not mark the summary in the drawer, where the open group shows the active link", () => {
  const { container } = renderSidebar("/personen", "OWNER_ADMIN", true);
  expect(container.querySelector(".navigation-more > summary")).not.toHaveAttribute("aria-current");
});
