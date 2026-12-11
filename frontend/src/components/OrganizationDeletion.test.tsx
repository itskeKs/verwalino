import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api/client";
import { OrganizationDeletion } from "./OrganizationDeletion";

vi.mock("../api/client", () => ({ api: { post: vi.fn() } }));
afterEach(() => vi.resetAllMocks());

type Retained = Record<string, { count: number; until: string; basis: string }>;
const row = (count: number, until = "2034-12-31") => ({ count, until, basis: "GoBD / ADR-0012; required dependencies" });

async function openPreview(retained: Retained, persons: number) {
  vi.mocked(api.post).mockResolvedValue({
    status: "requested", organization_name: "Verwaltung Nord GmbH", notice: "Hinweis.",
    retention: { retained, erased: { person: persons }, erased_fields: ["Ungebundene Namen"] },
  });
  render(<OrganizationDeletion changed={vi.fn()} download={vi.fn()} exporting={false} exportFeedback={null} exceeded={null} />);
  fireEvent.click(screen.getByRole("button", { name: "Organisation löschen" }));
  const dialog = await screen.findByRole("dialog");
  return within(dialog);
}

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
