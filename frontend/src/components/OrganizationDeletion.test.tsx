import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { OrganizationDeletion } from "./OrganizationDeletion";
import { Notice } from "./ui/notice";

vi.mock("../api/client", async original => ({ ...await original<typeof import("../api/client")>(), api: { post: vi.fn() } }));
afterEach(() => vi.resetAllMocks());

type Retained = Record<string, { count: number; until: string; basis: string }>;
const row = (count: number, until = "2034-12-31") => ({ count, until, basis: "GoBD / ADR-0012; required dependencies" });

function previewResponse(retained: Retained, persons: number) {
  return {
    status: "requested", organization_name: "Verwaltung Nord GmbH", notice: "Hinweis.",
    retention: { retained, erased: { person: persons }, erased_fields: ["Ungebundene Namen"] },
  };
}

async function openPreview(retained: Retained, persons: number) {
  vi.mocked(api.post).mockResolvedValue(previewResponse(retained, persons));
  render(<OrganizationDeletion changed={vi.fn()} download={vi.fn()} exporting={false} exportFeedback={null} exceeded={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Organisation löschen" }));
  const dialog = await screen.findByRole("dialog");
  return within(dialog);
}

it("returns keyboard focus to the deletion button after an asynchronous preview is dismissed", async () => {
  const user = userEvent.setup();
  render(<OrganizationDeletion changed={vi.fn()} download={vi.fn()} exporting={false} exportFeedback={null} exceeded={null} />);
  const opener = screen.getByRole("button", { name: "Organisation löschen" });
  await user.tab();
  expect(opener).toHaveFocus();
  // The second Enter activates the restored button without another focusin.
  for (let attempt = 0; attempt < 2; attempt++) {
    let resolve!: (value: ReturnType<typeof previewResponse>) => void;
    vi.mocked(api.post).mockReturnValue(new Promise(res => { resolve = res; }));
    await user.keyboard("{Enter}");
    expect(opener).toBeDisabled();
    // Model focus loss when the browser disables the pending button.
    document.body.tabIndex = -1;
    document.body.focus();
    document.body.removeAttribute("tabindex");
    expect(document.body).toHaveFocus();
    resolve(previewResponse({ audit_event: row(1) }, 2));
    await screen.findByRole("dialog");
    expect(opener).toBeEnabled();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(opener).toHaveFocus());
  }
});

it("says what each retention number counts and until when the records are kept", async () => {
  const dialog = await openPreview({ user: row(1), audit_event: row(6), payment: row(1234, "2033-06-30") }, 2);
  expect(dialog.getByText("Pseudonymisierte Nutzerkennungen: 1 Datensatz, aufzubewahren bis 31.12.2034")).toBeVisible();
  expect(dialog.getByText("Änderungsnachweise: 6 Datensätze, aufzubewahren bis 31.12.2034")).toBeVisible();
  expect(dialog.getByText("Gebuchte Zahlungen: 1.234 Datensätze, aufzubewahren bis 30.06.2033")).toBeVisible();
});

it.each([
  [0, "Keine Person wird ohne laufende Aufbewahrungspflicht anonymisiert."],
  [1, "1 Person wird ohne laufende Aufbewahrungspflicht anonymisiert."],
  [2, "2 Personen werden ohne laufende Aufbewahrungspflicht anonymisiert."],
  [1500, "1.500 Personen werden ohne laufende Aufbewahrungspflicht anonymisiert."],
])("uses the right grammatical number for %i anonymized persons", async (persons, sentence) => {
  const dialog = await openPreview({ audit_event: row(1) }, persons);
  expect(dialog.getByText(sentence, { exact: false })).toBeVisible();
});

it("groups the entities without their own label into one line per deadline", async () => {
  const dialog = await openPreview({
    bank_transaction: row(1), meeting: row(1), resolution: row(2), report_run: row(1), recipient: row(1),
    mailbox_message: row(1), import_batch: row(3, "2035-03-31"), audit_event: row(6),
  }, 1);
  const lines = dialog.getAllByRole("listitem").map(item => item.textContent);
  expect(lines.filter(line => line?.startsWith("Weitere historische Nachweise"))).toEqual([
    "Weitere historische Nachweise: 7 Datensätze, aufzubewahren bis 31.12.2034",
    "Weitere historische Nachweise: 3 Datensätze, aufzubewahren bis 31.03.2035",
  ]);
  expect(lines).toContain("Änderungsnachweise: 6 Datensätze, aufzubewahren bis 31.12.2034");
});

it("shows the outcome of the export under the recommendation, not inside its box, in the one scroll area of the dialog", async () => {
  vi.mocked(api.post).mockResolvedValue(previewResponse({ audit_event: row(1) }, 1));
  render(<OrganizationDeletion changed={vi.fn()} download={vi.fn()} exporting={false} exportFeedback={<Notice tone="success">Export erstellt.</Notice>} exceeded={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Organisation löschen" }));
  const dialog = await screen.findByRole("dialog");
  expect(dialog.className).not.toMatch(/overflow|max-h/);
  fireEvent.click(within(dialog).getByRole("button", { name: "Jetzt frischen Export erstellen" }));
  const outcome = within(dialog).getByRole("status");
  expect(outcome).toHaveTextContent("Export erstellt.");
  expect(document.querySelector(".ui-notice .ui-notice")).toBeNull();
});
