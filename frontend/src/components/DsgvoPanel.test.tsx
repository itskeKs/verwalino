import { confirmInApp } from "../test/confirm";
import { ConfirmProvider } from "./ui/confirm-dialog";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { DsgvoPanel } from "./DsgvoPanel";
import * as endpoints from "../api/endpoints";
import type { DsgvoStatus } from "../api/types";

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });
it("removes a previous export when renewed access is denied", async () => {
  const status: DsgvoStatus = { person_id: "one", applied: "NONE", already_anonymized: false,
    anonymized_at: null, processing_restricted: false, deletion_requested_at: null,
    has_active_relationship: false, erasable: true, decision: "ANONYMIZE_NOW", is_bound: false,
    purgeable_now: false, governing_retention_until: null, bindings: [] };
  vi.spyOn(endpoints, "getDsgvoStatus").mockResolvedValue(status);
  vi.spyOn(endpoints, "getDsgvoExport").mockResolvedValueOnce({
    person: { email: "export-only@example.test" }, roles: { vendor_ids: [], tenant_profile_ids: [], owner_profile_ids: [] },
    processing: { anonymized_at: null, processing_restricted: false, deletion_requested_at: null }, retention_bindings: [],
  }).mockRejectedValueOnce(new Error("Export access expired"));
  render(<DsgvoPanel personId="one" canPrepare canExport />);
  fireEvent.click(await screen.findByRole("button", { name: "Daten anzeigen (Art. 15)" }));
  await screen.findByText("export-only@example.test");
  fireEvent.click(screen.getByRole("button", { name: "Daten anzeigen (Art. 15)" }));
  await screen.findByText("Export access expired");
  expect(screen.queryByText("export-only@example.test")).not.toBeInTheDocument();
});

it("cancels a privacy request and ignores a late answer after navigation", async () => {
  vi.spyOn(endpoints, "getDsgvoStatus").mockResolvedValue({ bindings: [], decision: "ANONYMIZE_NOW" } as unknown as DsgvoStatus);
  const request = vi.spyOn(endpoints, "requestPersonDeletion");
  const view = render(<ConfirmProvider><DsgvoPanel personId="one" canPrepare canExport /></ConfirmProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Löschung beantragen (Art. 17)" }));
  await confirmInApp("Abbrechen");
  expect(request).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Löschung beantragen (Art. 17)" }));
  view.rerender(<ConfirmProvider><p>Andere Seite</p></ConfirmProvider>);
  await confirmInApp("Löschung beantragen");
  expect(request).not.toHaveBeenCalled();
});

it("asks for a deletion request and for an anonymisation with their own title and description, as danger actions", async () => {
  vi.spyOn(endpoints, "getDsgvoStatus").mockResolvedValue({ bindings: [], decision: "ANONYMIZE_NOW" } as unknown as DsgvoStatus);
  render(<ConfirmProvider><DsgvoPanel personId="one" canPrepare canExport /></ConfirmProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "Löschung beantragen (Art. 17)" }));
  let dialog = within(await screen.findByRole("dialog", { name: "Löschung beantragen?" }));
  expect(dialog.getByText("Ohne Aufbewahrungsbindung werden die Stammdaten sofort anonymisiert.")).toBeVisible();
  expect(dialog.getByRole("button", { name: "Löschung beantragen" })).toHaveClass("btn--danger");
  await confirmInApp("Abbrechen");
  fireEvent.click(screen.getByRole("button", { name: "Anonymisieren" }));
  dialog = within(await screen.findByRole("dialog", { name: "Personenstammdaten unwiderruflich anonymisieren?" }));
  expect(dialog.getByText("Aufbewahrungspflichtige Belege bleiben unverändert.")).toBeVisible();
  expect(dialog.getByRole("button", { name: "Anonymisieren" })).toHaveClass("btn--danger");
});

it("names every retention binding in German, also one it does not know", async () => {
  const bindings = ["FINALIZED_LEASE", "SOMETHING_NEW"].map(kind => ({ kind, entity_type: "x", entity_id: kind, retention_until: null }));
  vi.spyOn(endpoints, "getDsgvoStatus").mockResolvedValue({ bindings, decision: "RESTRICT" } as unknown as DsgvoStatus);
  render(<DsgvoPanel personId="one" canPrepare canExport />);
  expect(await screen.findByText("Mietvertrag in finalisierter Betriebskostenabrechnung")).toBeVisible();
  expect(screen.getByText("Unbekannte Bindung")).toBeVisible();
  expect(screen.queryByText(/FINALIZED_LEASE|SOMETHING_NEW/)).not.toBeInTheDocument();
});

it("says that the server cannot be reached when the state cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  render(<DsgvoPanel personId="one" canPrepare canExport />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});
