import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api, ApiError } from "../api/client";
import { chooseOption } from "../test/select";
import { MemoryRouter } from "react-router-dom";
import { AccessCoveragePanel } from "./AccessCoveragePanel";
import { AccessDispositionPanel } from "./AccessDispositionPanel";

const items = [
  { id: "invoice_document:one", kind: "invoice_document", resource_id: "one", label: "Hochgeladen am 02.10.2026, 12:00", findings: ["UNKNOWN_CUSTODY"], disposition: "RETAIN_BLOCKED" },
  { id: "member:two", kind: "member", resource_id: "two", findings: ["EXPLICIT_TEAM_ASSIGNMENT_REVIEW"], disposition: "TEAM_REVIEW" },
];
const state = { manifest_digest: "a".repeat(64), assessment_digest: "b".repeat(64), current: true, reviewed: true, acceptance_available: true,
  ready_count: 0, retained_count: 1, team_count: 1, blocker_count: 0, active_work_count: 0, acceptance: null };
const receipt = { id: "accepted", accepted_at: "2026-10-02T21:00:00Z", reason: "Keep restricted legacy source", retained_count: 1, team_count: 1 };
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
const panel = (chosen?: (decision: unknown) => void, loaded = true) => <AccessDispositionPanel snapshotId="snapshot" reviewed generatedAt="2026-10-02T20:00:00Z" complete memberName={() => loaded ? "Anna Weber" : "Teammitglied nicht verfügbar"} memberLoaded={() => loaded} onDecisionSelected={chosen} />;
const button = () => screen.getByRole("button", { name: "Altbestandsentscheidung speichern" });
async function fill() {
  await screen.findByText("Nach Umstellung weiterhin gesperrt aufbewahren");
  fireEvent.change(screen.getByLabelText("Begründung der Altbestandsentscheidung"), { target: { value: receipt.reason } });
  for (const checkbox of screen.getAllByRole("checkbox")) fireEvent.click(checkbox);
}
function getMock(status = state) {
  return vi.spyOn(api, "get").mockImplementation(async url => url.includes("/items") ? { items, next_cursor: null } : status);
}

it("requires both explicit acknowledgments and every page", async () => {
  const get = vi.spyOn(api, "get").mockImplementation(async url => url.includes("/items") ? { items: [items[0]], next_cursor: "next" } : state);
  const post = vi.spyOn(api, "post");
  render(panel());
  await fill();
  expect(button()).toBeDisabled();
  expect(post).not.toHaveBeenCalled();
  get.mockImplementation(async url => url.includes("/items") ? { items: [items[1]], next_cursor: null } : state);
  fireEvent.click(screen.getByRole("button", { name: "Weitere laden" }));
  await waitFor(() => expect(button()).toBeEnabled());
  fireEvent.click(screen.getAllByRole("checkbox")[0]);
  expect(button()).toBeDisabled();
});

it("requires the member names even after all pages have loaded", async () => {
  getMock();
  const { rerender } = render(panel(undefined, false));
  await fill();
  expect(button()).toBeDisabled();
  expect(screen.getByText(/Speichern ist erst möglich/)).toBeVisible();
  rerender(<AccessDispositionPanel {...panel().props} complete={false} />);
  expect(button()).toBeDisabled();
  rerender(panel());
  expect(button()).toBeEnabled();
});

it("retains the exact decision after response loss and returns its saved receipt", async () => {
  const get = getMock();
  const post = vi.spyOn(api, "post").mockRejectedValueOnce(new Error("lost response")).mockResolvedValueOnce(receipt);
  render(panel());
  await fill(); fireEvent.click(button());
  await screen.findByText(/Entscheidung nicht bestätigt/);
  expect(screen.getByLabelText("Begründung der Altbestandsentscheidung")).toHaveValue(receipt.reason);
  get.mockResolvedValue({ ...state, acceptance: receipt, acceptance_available: false });
  fireEvent.click(button());
  await screen.findByText(/Entscheidung gespeichert/);
  expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  expect(screen.queryByRole("button", { name: /aktivieren/i })).not.toBeInTheDocument();
});

it("requires fresh acknowledgment after stale evidence", async () => {
  getMock();
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, "stale"));
  render(panel());
  await fill(); fireEvent.click(button());
  await screen.findByText(/Die Grundlage ist veraltet/);
  expect(button()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Entscheidungsgrundlage erneut laden" }));
  await waitFor(() => expect(screen.getAllByRole("checkbox")[0]).toBeEnabled());
  expect(screen.getAllByRole("checkbox")[0]).not.toBeChecked();
  expect(screen.getByLabelText("Begründung der Altbestandsentscheidung")).toHaveValue(receipt.reason);
});

it("names each entry and hands the chosen decision on with the date of its stand", async () => {
  getMock({ ...state, acceptance: receipt, acceptance_available: false } as unknown as typeof state);
  const chosen = vi.fn();
  render(panel(chosen));
  expect(await screen.findByText("Anna Weber")).toBeVisible();
  expect(screen.getByText("Hochgeladen am 02.10.2026, 12:00")).toBeVisible();
  expect(screen.queryByText(/Kennung/)).not.toBeInTheDocument();
  const choose = screen.getByRole("button", { name: "Als Grundlage für die Umstellung auswählen" });
  await waitFor(() => expect(choose).toBeEnabled());
  fireEvent.click(choose); fireEvent.click(choose);
  expect(chosen.mock.calls[0][0]).toMatchObject({ id: "accepted", generated_at: "2026-10-02T20:00:00Z" });
  // The same decision is the same object: choosing it again does not start the access mode over.
  expect(chosen.mock.calls[1][0]).toBe(chosen.mock.calls[0][0]);
});

it("blocks unresolved resources and work even after acknowledgment", async () => {
  getMock({ ...state, blocker_count: 1, active_work_count: 1, acceptance_available: false });
  render(panel());
  await fill();
  expect(button()).toBeDisabled();
  expect(screen.getByText(/Offene Einträge und laufende Vorgänge müssen/)).toBeInTheDocument();
});

it("never treats receipt replay as a verified current assessment", async () => {
  const get = getMock();
  vi.spyOn(api, "post").mockResolvedValue(receipt);
  render(panel());
  await fill();
  get.mockRejectedValue(new Error("status unavailable"));
  fireEvent.click(button());
  await screen.findByText(/Der aktuelle Stand ist nicht bestätigt/);
  expect(screen.queryByRole("button", { name: "Altbestandsentscheidung speichern" })).not.toBeInTheDocument();
});

it.each([
  ["/items", "Entscheidungseinträge erneut laden"],
  ["/disposition", "Entscheidungsgrundlage erneut laden"],
])("brings a failed reload of %s into view, not the failed first load", async (failing, label) => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(async url => {
      if (url.endsWith(failing) || url.includes(`${failing}?`)) return later(new Error("lost"));
      return url.includes("/items") ? { items, next_cursor: null } : state;
    });
    render(panel());
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: label }));
      // The press itself does not move the page to the message it is about to replace.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});

it.each(["captured", "selected"])("unlocks the prepared decision when the %s snapshot is reviewed", async mode => {
  const snapshot = { id: "snapshot", generated_at: receipt.accepted_at, manifest_digest: state.manifest_digest,
    item_count: items.length, finding_count: 2, review: null };
  const review = { id: "review", reviewed_at: receipt.accepted_at, finding_count: 2 };
  let reviewed = false;
  vi.spyOn(api, "post").mockImplementation(async url => {
    if (url.endsWith("/review")) { reviewed = true; return review; }
    return snapshot;
  });
  vi.spyOn(api, "get").mockImplementation(async url => {
    if (url === "/api/users") return [{ id: "two", display_name: "Anna Weber", email: "anna@example.test" }];
    if (url.endsWith("/grant-proposal")) return null;
    if (url.endsWith("/disposition")) return { ...state, reviewed, acceptance_available: reviewed };
    if (url.includes("/items")) return { items: items.map(item => ({ ...item, references: {}, audience: [] })), next_cursor: null };
    if (reviewed) await new Promise(resolve => setTimeout(resolve, 10));
    return { items: [{ ...snapshot, review: reviewed ? review : null }], next_cursor: null };
  });
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  if (mode === "captured") fireEvent.click(screen.getByRole("button", { name: "Neuen Prüfstand erfassen" }));
  else chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  const reminder = "Zuerst den vollständigen Prüfstand als geprüft vermerken.";
  await screen.findByText(reminder);
  await fill();
  expect(button()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Stand als geprüft vermerken" }));
  await screen.findByText(/Prüfvermerk gespeichert/);
  await waitFor(() => expect(screen.queryByText(reminder)).toBeNull());
  await screen.findAllByText(/2 Einträge · geprüft/);
  expect(screen.getByLabelText("Begründung der Altbestandsentscheidung")).toHaveValue(receipt.reason);
  await waitFor(() => expect(button()).toBeEnabled());
});

it("requires fresh acknowledgments when review returns a different assessment", async () => {
  const get = getMock({ ...state, reviewed: false, acceptance_available: false });
  const { rerender } = render(<AccessDispositionPanel {...panel().props} reviewed={false} />);
  await fill();
  for (const box of screen.getAllByRole("checkbox")) expect(box).toBeChecked();
  get.mockResolvedValueOnce({ ...state, assessment_digest: "c".repeat(64) });
  rerender(panel());
  await waitFor(() => expect(screen.getAllByRole("checkbox")[0]).toBeEnabled());
  for (const box of screen.getAllByRole("checkbox")) expect(box).not.toBeChecked();
  expect(button()).toBeDisabled();
});
