import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { OrganizationDeletionBanner } from "./OrganizationDeletionBanner";

const auth = vi.hoisted(() => ({ role: "OWNER_ADMIN" }));
vi.mock("../api/client", async original => ({ ...await original<typeof import("../api/client")>(), api: { get: vi.fn(), post: vi.fn() } }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role: auth.role } }) }));
beforeEach(() => { auth.role = "OWNER_ADMIN"; });
afterEach(() => vi.resetAllMocks());

const COOLING_OFF = { deletion: { status: "cooling_off", execute_after: "2026-11-07T12:00:00Z" } };
const REVOKE_SENTENCE = "Bis zur Durchführung können Sie die Löschung widerrufen.";

it("tells the administrator the deadline and the revoke option", async () => {
  vi.mocked(api.get).mockResolvedValue(COOLING_OFF);
  render(<OrganizationDeletionBanner />);
  const banner = await screen.findByRole("note");
  expect(banner).toHaveTextContent("Ihre Organisation ist schreibgeschützt");
  expect(banner).toHaveTextContent("frühestens ab 07.11.2026");
  expect(banner).toHaveTextContent(REVOKE_SENTENCE);
  expect(within(banner).getByRole("button", { name: "Löschung widerrufen" })).toBeEnabled();
});

it.each(["CLERK", "READ_ONLY"])("does not offer %s a revocation it cannot perform and says who can", async role => {
  auth.role = role;
  vi.mocked(api.get).mockResolvedValue(COOLING_OFF);
  render(<OrganizationDeletionBanner />);
  const banner = await screen.findByRole("note");
  expect(banner).toHaveTextContent("frühestens ab 07.11.2026");
  expect(banner).not.toHaveTextContent(REVOKE_SENTENCE);
  expect(within(banner).queryByRole("button")).not.toBeInTheDocument();
  expect(banner).toHaveTextContent("Nur Inhaber/Admin kann die Löschung widerrufen.");
});

it("asks before revoking, revokes only on confirmation and states the outcome", async () => {
  vi.mocked(api.get).mockResolvedValue(COOLING_OFF);
  render(<OrganizationDeletionBanner />);
  fireEvent.click(await screen.findByRole("button", { name: "Löschung widerrufen" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog).toHaveTextContent("Die vorgemerkte Löschung wird nicht durchgeführt");
  expect(dialog).toHaveTextContent("wieder bearbeitbar");
  expect(api.post).not.toHaveBeenCalled();

  fireEvent.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(api.post).not.toHaveBeenCalled();
  expect(screen.getByRole("note")).toHaveTextContent("frühestens ab 07.11.2026");

  fireEvent.click(screen.getByRole("button", { name: "Löschung widerrufen" }));
  vi.mocked(api.post).mockResolvedValue({ status: "cancelled" });
  vi.mocked(api.get).mockResolvedValue({ deletion: { status: "cancelled", execute_after: null } });
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Löschung widerrufen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/organizations/deletion/cancel"));
  const outcome = await screen.findByText("Die Löschung Ihrer Organisation wurde widerrufen. Ihre Organisation ist wieder bearbeitbar.");
  expect(outcome.closest("[role=status]")).not.toHaveTextContent("frühestens ab");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Löschung widerrufen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Schließen" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

it("keeps the confirmation open with the refusal when revoking fails, and claims no success", async () => {
  vi.mocked(api.get).mockResolvedValue(COOLING_OFF);
  vi.mocked(api.post).mockRejectedValueOnce(new Error("Widerruf fehlgeschlagen."));
  render(<OrganizationDeletionBanner />);
  fireEvent.click(await screen.findByRole("button", { name: "Löschung widerrufen" }));
  fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Löschung widerrufen" }));
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Widerruf fehlgeschlagen.");
  expect(screen.queryByText(/wurde widerrufen/)).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Löschung widerrufen" })).toBeEnabled();
});

it("shows nothing outside the cooling-off period", async () => {
  vi.mocked(api.get).mockResolvedValue({ deletion: null });
  render(<OrganizationDeletionBanner />);
  await waitFor(() => expect(api.get).toHaveBeenCalled());
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});
