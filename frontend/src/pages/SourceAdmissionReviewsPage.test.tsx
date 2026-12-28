import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SourceAdmissionReviewsPage } from "./SourceAdmissionReviewsPage";
import { api, ApiError } from "../api/client";

const source = { id: "original", document_id: "original", import_id: "import", property_id: "property", property_name: "Haus am Park",
  title: "Teilungserklärung", original_filename: "declaration.pdf", draft_revision: 7, content_sha256: "a".repeat(64), can_preview: true };
let role = "OWNER_ADMIN";
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { role } }) }));
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(() => { cleanup(); vi.restoreAllMocks(); role = "OWNER_ADMIN"; });
function show(path = "/quellenfreigaben") {
  render(<MemoryRouter initialEntries={[path]}><Routes><Route path="/berechtigungen/pruefungen" element={<SourceAdmissionReviewsPage />} /><Route path="/quellenfreigaben" element={<SourceAdmissionReviewsPage />} /><Route path="/quellenfreigaben/:reviewId" element={<SourceAdmissionReviewsPage />} /></Routes></MemoryRouter>);
}

it("hides the original link when the current export check denies preview", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [{ ...source, can_preview: false }], next_cursor: null });
  show();
  expect(await screen.findByText("Die Originaldatei ist mit Ihren aktuellen Rechten nicht zugänglich.")).toBeVisible();
  expect(screen.queryByRole("link", { name: /Original prüfen/ })).not.toBeInTheDocument();
});

it("requires explicit source review and retains the exact command after a lost response", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  const post = vi.spyOn(api, "post").mockRejectedValueOnce(new Error("Lost response")).mockResolvedValue({ ...source, id: "review", domain_id: "domain", reviewed_by: "actor", reason: "Original und Ziel geprüft", created_at: "2026-10-02T12:00:00Z" });
  show();
  expect(await screen.findByRole("button", { name: "Quelle freigeben" })).toBeDisabled();
  expect(screen.queryByText(/Zugriffskontrolle ist noch nicht aktiviert/)).toBeNull();
  expect(screen.getByRole("link", { name: "Offene Prüfungen" })).toHaveAttribute("href", "/berechtigungen/pruefungen");
  expect(screen.getByText("Quellenfreigaben: 1 geladen")).toBeVisible();
  expect(screen.getByRole("link", { name: /Original prüfen/ })).toHaveAttribute("href", "/api/property-source-admission-reviews/originals/original/content");
  fireEvent.change(screen.getByLabelText("Begründung der Quellenfreigabe"), { target: { value: "Original und Ziel geprüft" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Quelle freigeben" }));
  await screen.findByText(/Keine bestätigte Antwort erhalten/);
  expect(screen.getByLabelText("Begründung der Quellenfreigabe")).toHaveValue("Original und Ziel geprüft");
  expect(screen.getByLabelText("Begründung der Quellenfreigabe")).toBeDisabled();
  expect(screen.getByRole("checkbox")).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Denselben Auftrag wiederholen" }));
  await screen.findByRole("link", { name: "Freigabenachweis öffnen" });
  expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  expect(post.mock.calls[0][1]).toEqual({ document_id: "original", import_id: "import", draft_revision: 7, content_sha256: "a".repeat(64), reason: "Original und Ziel geprüft" });
});

it("shows current denial without a success receipt", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(404, "Unavailable"));
  show();
  await screen.findByRole("checkbox");
  fireEvent.change(screen.getByLabelText("Begründung der Quellenfreigabe"), { target: { value: "Geprüft" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Quelle freigeben" }));
  await screen.findByText("Die Quelle ist mit Ihren aktuellen Rechten nicht mehr verfügbar.");
  expect(screen.queryByRole("region", { name: "Freigabenachweis" })).not.toBeInTheDocument();
});

it("loads a stable receipt and hides it when current access is denied", async () => {
  vi.spyOn(api, "get").mockRejectedValue(new ApiError(404, "Unavailable"));
  show("/quellenfreigaben/review");
  await screen.findByText("Freigabenachweis mit Ihren aktuellen Rechten nicht verfügbar.");
  expect(screen.queryByRole("button", { name: "Quelle freigeben" })).not.toBeInTheDocument();
});

it("does not request pending sources for read-only members", () => {
  role = "VIEWER";
  const get = vi.spyOn(api, "get");
  show();
  expect(screen.getByText("Quellenfreigaben erfordern Schreibrechte.")).toBeVisible();
  expect(get).not.toHaveBeenCalled();
});

it("reloads a changed source after a definitive conflict and submits a newly confirmed command", async () => {
  const get = vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  const post = vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, "Stale revision"));
  show();
  await screen.findByRole("checkbox");
  fireEvent.change(screen.getByLabelText("Begründung der Quellenfreigabe"), { target: { value: "Erste Prüfung" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Quelle freigeben" }));
  await screen.findByText(/Der Prüfstand hat sich geändert/);
  get.mockResolvedValue({ items: [{ ...source, draft_revision: 8 }], next_cursor: null });
  fireEvent.click(screen.getByRole("button", { name: "Liste neu laden" }));
  await screen.findByText(/Revision 8/);
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByLabelText("Begründung der Quellenfreigabe")).toBeEnabled();
  fireEvent.change(screen.getByLabelText("Begründung der Quellenfreigabe"), { target: { value: "Neue Revision geprüft" } });
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button", { name: "Quelle freigeben" }));
  await screen.findByText(/Der Prüfstand hat sich geändert/);
  expect(post.mock.calls[1][1]).toMatchObject({ draft_revision: 8, reason: "Neue Revision geprüft" });
  expect(post.mock.calls[1][2]?.headers).not.toEqual(post.mock.calls[0][2]?.headers);
});

it("keeps clerks on their source reviews without an admin-only link", async () => {
  role = "CLERK";
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  show();
  expect(await screen.findByRole("button", { name: "Quelle freigeben" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "Offene Prüfungen" })).not.toBeInTheDocument();
});

it("omits the reviews self-link inside the combined page", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  show("/berechtigungen/pruefungen");
  await screen.findByRole("button", { name: "Quelle freigeben" });
  expect(screen.queryByRole("link", { name: "Offene Prüfungen" })).not.toBeInTheDocument();
});

it("styles the admin navigation link on a standalone source list", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: null });
  show();
  expect(await screen.findByRole("link", { name: "Offene Prüfungen" })).toHaveClass("link");
});


it("labels a partial page as loaded entries rather than an open total", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [source], next_cursor: "next-page" });
  show();
  expect(await screen.findByText("Quellenfreigaben: 1 geladen · weitere verfügbar")).toBeVisible();
});

it("brings a failed reload of the list into view, not the failed first load", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(() => later(new ApiError(503, "Abruf fehlgeschlagen.")));
    show();
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Liste neu laden" }));
      // The press itself does not move the page to the message it is about to replace.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});
