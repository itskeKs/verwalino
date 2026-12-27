import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { MandateQuarantinePage } from "./MandateQuarantinePage";
import { api } from "../api/client";
import * as auth from "../auth/useAuth";

const row = { id: "original-id", document_id: "original-id", snapshot_digest: "a".repeat(64), observed_at: "2026-10-02T12:00:00Z", disposition: null };
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
function show(role: "OWNER_ADMIN" | "CLERK" = "OWNER_ADMIN", path = "/") {
  vi.spyOn(auth, "useAuth").mockReturnValue({ loading: false, session: { user_id: "actor", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() });
  render(<MemoryRouter initialEntries={[path]}><MandateQuarantinePage /></MemoryRouter>);
}

it("requires explicit confirmation and reuses the request key after a lost response", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [row], next_cursor: null });
  const post = vi.spyOn(api, "post").mockRejectedValueOnce(new Error("Response lost")).mockResolvedValueOnce({ id: "receipt", document_id: row.id, reason: "CUSTODY_UNVERIFIED", reviewed_at: row.observed_at });
  show();
  const button = await screen.findByRole("button", { name: "Quarantäne als geprüft vermerken" });
  expect(screen.getByRole("link", { name: "Offene Prüfungen" })).toHaveAttribute("href", "/berechtigungen/pruefungen");
  expect(screen.getByText("Mandatsunterlagen: 1 geladen")).toBeVisible();
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(button); await screen.findByRole("alert");
  fireEvent.click(button); await screen.findByText(/Quarantäne geprüft ·/);
  expect(post.mock.calls[0][2]).toEqual(post.mock.calls[1][2]);
  expect(post.mock.calls[0][2]?.headers).toHaveProperty("Idempotency-Key");
  expect(screen.queryByRole("button", { name: "Quarantäne als geprüft vermerken" })).toBeNull();
});

it("clears stale observations after a failed reload and retries", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValueOnce({ items: [row], next_cursor: null }).mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValueOnce({ items: [row], next_cursor: null });
  show();await screen.findByRole("heading", { name: "Original original-id" });
  fireEvent.click(screen.getByRole("button", { name: "Quarantäne neu laden" }));await screen.findByRole("alert");
  expect(screen.queryByRole("heading", { name: "Original original-id" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Quarantäne neu laden" }));await screen.findByRole("heading", { name: "Original original-id" });
  await waitFor(() => expect(get).toHaveBeenCalledTimes(3));
});

it("never fetches the administrative inventory for a clerk", () => {
  const get = vi.spyOn(api, "get");show("CLERK");
  expect(screen.getByText("Zugriff nur für Inhaber/Admin.")).toBeVisible();expect(get).not.toHaveBeenCalled();
});


it("uses the server disposition after refreshing a lost response", async () => {
  let reviewed = false;
  vi.spyOn(api, "get").mockImplementation(async () => ({ items: [{ ...row, disposition: reviewed ? {
    id: "receipt", document_id: row.id, reason: "CUSTODY_UNVERIFIED", reviewed_at: row.observed_at,
  } : null }], next_cursor: null }));
  vi.spyOn(api, "post").mockImplementation(async () => { reviewed = true; throw new Error("Response lost after commit"); });
  show();await screen.findByRole("button", { name: "Quarantäne als geprüft vermerken" });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Quarantäne als geprüft vermerken" }));await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Quarantäne neu laden" }));
  await screen.findByText(/Quarantäne geprüft ·/);
  expect(screen.queryByRole("button", { name: "Quarantäne als geprüft vermerken" })).toBeNull();
});

it("omits the reviews self-link inside the combined page", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [row], next_cursor: null });
  show("OWNER_ADMIN", "/berechtigungen/pruefungen");
  await screen.findByRole("button", { name: "Quarantäne als geprüft vermerken" });
  expect(screen.queryByRole("link", { name: "Offene Prüfungen" })).not.toBeInTheDocument();
});

it("styles the link back to the combined reviews from a standalone list", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [row], next_cursor: null });
  show();
  expect(await screen.findByRole("link", { name: "Offene Prüfungen" })).toHaveClass("link");
});


it("labels a partial page as loaded entries rather than an open total", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [{ ...row, disposition: { id: "receipt", reviewed_at: row.observed_at } }], next_cursor: "next-page" });
  show();
  expect(await screen.findByText("Mandatsunterlagen: 1 geladen · weitere verfügbar")).toBeVisible();
  expect(screen.getByText("Die Liste enthält auch bereits geprüfte Einträge.")).toBeVisible();
});

it("brings a failed reload into view, not the failed first load", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(() => later(new Error("Unavailable")));
    show();
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Quarantäne neu laden" }));
      // The press itself does not move the page to the message it is about to replace.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});
