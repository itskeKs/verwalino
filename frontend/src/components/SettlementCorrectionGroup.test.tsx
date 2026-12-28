import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import * as api from "../api/endpoints";
import { ApiError } from "../api/client";
import type { SettlementRun, CostEntry } from "../api/types";
import { CorrectionGroupSuccess, SettlementCorrectionGroup } from "./SettlementCorrectionGroup";

vi.mock("../api/endpoints", () => ({
  listSettlements: vi.fn(), previewSettlementCorrectionGroup: vi.fn(), finalizeSettlementCorrectionGroup: vi.fn(),
}));
afterEach(() => { cleanup(); vi.resetAllMocks(); });
const run = { id: "a", management_mandate_id: "m", lease_agreement_id: "lease-a", property_id: "p", unit_id: "u", run_type: "BK_MIETER", status: "draft",
  period_start: "2025-01-01", period_end: "2025-12-31" } as SettlementRun;
const manual = { cost_entry_id: "c", unit_id: "u", amount: "80.00" };
const members = ["39.67", "40.33"].map((amount, i) => ({ run_id: i ? "b" : "a", total_cost: amount, balance: amount }));
const preview = { members, preview_digest: "a".repeat(64) };
const fallback = "Die gemeinsame Prüfung ist nicht möglich. Bitte prüfen Sie die Angaben der einzelnen Korrekturen.";
const missingAmount = "Für diesen Mietzeitraum fehlt ein Betrag. Bitte geben Sie einen Betrag ein, auch wenn dieser 0,00 € beträgt.";
const check = () => fireEvent.click(screen.getByText("Gemeinsam prüfen"));
const finish = () => screen.getByText("Gemeinsam finalisieren");

async function open() {
  const reload = vi.fn();
  vi.mocked(api.listSettlements).mockResolvedValue([
    { ...run, id: "b", extra_inputs: { manual_amounts: [manual, { ...manual, unit_id: "other-unit", amount: "10.00" }], external_amounts: [], unit_metrics: [] } },
    run, { ...run, id: "first" },
    ...["49.59", "50.41"].map((value, i) => ({ ...run, id: "old" + i, status: "finalized" as const,
      superseded_by_id: i ? "b" : "a", total_cost: value, balance: value,
      extra_inputs: { manual_amounts: [manual], external_amounts: [], unit_metrics: [] } })),
  ]);
  vi.mocked(api.previewSettlementCorrectionGroup).mockResolvedValue(preview);
  render(<MemoryRouter><SettlementCorrectionGroup run={run} label={item => item.id} notice="GoBD"
    costs={[{ id: "c", tenant_distribution_key: "MANUELLER_BETRAG", service_period_from: run.period_start,
      service_period_to: run.period_end } as CostEntry]} costLabel={() => "Gartenpflege"}
    manual={[{ ...manual, amount: "80,00" }]} external={[]} onSuccess={reload} /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Korrekturen gemeinsam finalisieren"));
  expect(api.listSettlements).toHaveBeenCalledWith("p");
  expect(screen.getAllByDisplayValue("80,00")).toHaveLength(2);
  return reload;
}

it("compares the two replacements with their originals and invalidates the preview on edit", async () => {
  await open();
  expect(finish()).toBeDisabled();
  check();
  expect(await screen.findByText(/49,59 €/)).toBeVisible();
  expect(screen.getByText(/39,67 €/)).toBeVisible();
  expect(finish()).toBeEnabled();
  fireEvent.change(screen.getAllByRole("textbox")[1], { target: { value: "0" } });
  expect(finish()).toBeDisabled();
  check();
  expect(api.previewSettlementCorrectionGroup).toHaveBeenLastCalledWith({ members: [
    { run_id: "a", manual_amounts: [manual], external_amounts: [] },
    { run_id: "b", manual_amounts: [{ ...manual, amount: "0.00" }], external_amounts: [] },
  ] });
});

// The balance of a comparison names its direction and has no sign; the costs keep their form (#1401, 2026-12-25).
it("names the direction of the balance in the comparison instead of a minus", async () => {
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockResolvedValue({ preview_digest: "a".repeat(64), members: [
    { run_id: "a", total_cost: "2015.40", balance: "-144.60" }, { run_id: "b", total_cost: "0.00", balance: "0.00" },
  ] });
  check();
  expect(await screen.findByText("2.015,40 € / Guthaben 144,60 €")).toBeVisible();
  expect(screen.getByText("0,00 € / 0,00 €")).toBeVisible();
  expect(screen.getByText("49,59 € / Nachzahlung 49,59 €")).toBeVisible();
  expect(screen.queryByText(/-144,60/)).toBeNull();
});

it("marks the refused member and summarizes a refusal without displaying its raw message", async () => {
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422, "Betrag prüfen", undefined, undefined, { settlement_run_id: "b", cost_entry_id: "c" }));
  check();
  expect(await screen.findAllByText(fallback)).toHaveLength(1);
  expect(screen.queryByText("Betrag prüfen")).not.toBeInTheDocument();
  expect(within(screen.getByRole("group", { name: "b" })).getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
});

it("keeps the typed amounts when the preview goes stale", async () => {
  await open();
  vi.mocked(api.finalizeSettlementCorrectionGroup).mockRejectedValue(new ApiError(409, "Vorschau veraltet", "correction_group_stale"));
  check();
  await screen.findByRole("table");
  fireEvent.click(finish());
  expect(await screen.findByRole("alert")).toHaveTextContent("Die Vorschau ist nicht mehr aktuell. Bitte prüfen Sie die Korrekturen erneut.");
  expect(screen.getAllByDisplayValue("80,00")).toHaveLength(2);
  expect(finish()).toBeDisabled();
});

it("confirms the reviewed digest and reloads with links to the finalized statements", async () => {
  const reload = await open();
  vi.mocked(api.finalizeSettlementCorrectionGroup).mockResolvedValue({ members });
  check();
  await screen.findByRole("table");
  fireEvent.click(finish());
  await vi.waitFor(() => expect(reload).toHaveBeenCalled());
  cleanup();
  render(<MemoryRouter><CorrectionGroupSuccess runs={reload.mock.calls[0][0]} label={item => item.id} /></MemoryRouter>);
  expect(await screen.findByText("2 Korrekturen finalisiert.")).toBeVisible();
  expect(screen.getAllByRole("link").map(a => a.getAttribute("href"))).toEqual(["/abrechnungen/a", "/abrechnungen/b"]);
  expect(api.finalizeSettlementCorrectionGroup).toHaveBeenCalledWith(expect.objectContaining({ preview_digest: preview.preview_digest }));
  expect(reload).toHaveBeenCalled();
});

it("keeps dated external amounts for the counted cost even while a later version is a draft", async () => {
  const saved = { cost_entry_id: "provider", unit_id: "u", tenant_amount: "40.33",
    period_from: "2025-07-01", period_to: "2025-12-31" };
  vi.mocked(api.listSettlements).mockResolvedValue([
    run, { ...run, id: "b", extra_inputs: { manual_amounts: [], unit_metrics: [], external_amounts: [saved] } },
    ...["a", "b"].map(id => ({ ...run, id: "old" + id, status: "finalized" as const, superseded_by_id: id,
      extra_inputs: { external_amounts: [saved], manual_amounts: [], unit_metrics: [] } })),
  ]);
  const cost = { id: "provider", tenant_distribution_key: "EXTERNE_ABRECHNUNG",
    service_period_from: run.period_start, service_period_to: run.period_end,
    superseded_by_id: "pending", counted_entry_id: "provider" } as CostEntry;
  render(<MemoryRouter><SettlementCorrectionGroup run={run} label={item => item.id} notice="GoBD"
    costs={[cost, { ...cost, id: "old" }, { ...cost, id: "later", counted_entry_id: "later", service_period_from: "2026-01-01" }]}
    leases={[{ id: "lease-a", valid_from: "2020-01-01", valid_to: "2025-06-30" }]}
    costLabel={() => "Wasser"} manual={[]} external={[]} onSuccess={vi.fn()} /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Korrekturen gemeinsam finalisieren"));
  expect(screen.getAllByLabelText(/Externe Abrechnung/)).toHaveLength(2);
  expect(screen.getByDisplayValue("40,33")).toBeVisible();
  fireEvent.change(screen.getAllByRole("textbox")[0], { target: { value: "39,67" } });
  check();
  expect(api.previewSettlementCorrectionGroup).toHaveBeenCalledWith({ members: [
    { run_id: "a", manual_amounts: [], external_amounts: [
      { ...saved, tenant_amount: "39.67", period_from: "2025-01-01", period_to: "2025-06-30" },
    ] },
    { run_id: "b", manual_amounts: [], external_amounts: [saved] },
  ] });
});

it("marks the blank field when the server refuses a missing billable amount", async () => {
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422,
    "Manueller Betrag für Gartenpflege fehlt.", "correction_group_direct_amount_required", undefined,
    { settlement_run_id: "a", cost_entry_id: "c" }));
  const field = screen.getAllByRole("textbox")[0];
  fireEvent.change(field, { target: { value: "" } });
  check();
  expect(await screen.findByRole("alert")).toHaveTextContent(missingAmount);
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(field.closest("fieldset")).not.toHaveAttribute("aria-invalid");
  expect(finish()).toBeDisabled();
  expect(api.previewSettlementCorrectionGroup).toHaveBeenCalledWith({ members: [
    { run_id: "a", manual_amounts: [], external_amounts: [] },
    { run_id: "b", manual_amounts: [manual], external_amounts: [] },
  ] });
});

const refusalCases = [
  [422, "correction_group_direct_amount_required", missingAmount],
  [422, "correction_group_not_correction", "Nur Korrekturabrechnungen im Entwurf können gemeinsam finalisiert werden."],
  [422, "correction_group_mixed", "Gemeinsam finalisiert werden können nur Korrekturabrechnungen desselben Objekts und desselben Abrechnungskreises."],
  [422, "correction_group_unlinked", "Diese Korrektur hat keine gemeinsame Kostenposition mit den anderen Korrekturen. Bitte finalisieren Sie sie einzeln."],
  [422, "direct_amounts_exceed_cost", "Die eingegebenen Beträge überschreiten den umlagefähigen Betrag einer Kostenposition. Bitte prüfen Sie die Beträge der Korrektur."],
  [422, "direct_amounts_across_statements_exceed_cost", "Die Beträge über alle Abrechnungen überschreiten den umlagefähigen Betrag einer Kostenposition. Bitte prüfen Sie die Beträge der Korrekturen."],
  [422, "manual_amount_differs_across_statements", "Der manuelle Betrag derselben Einheit weicht zwischen Abrechnungen ab. Bitte gleichen Sie die Beträge an."],
  [422, "apportionable_amount_exceeds_cost", "Der umlagefähige Betrag überschreitet die Gesamtkosten einer Kostenposition. Bitte prüfen Sie die Kostenposition."],
  [422, "financial_inputs_incomplete", "Die Datengrundlage ist unvollständig oder wurde geändert. Bitte prüfen und bestätigen Sie die Datengrundlage der Korrekturen erneut."],
  [409, "correction_group_stale", "Die Vorschau ist nicht mehr aktuell. Bitte prüfen Sie die Korrekturen erneut."],
  [409, "settlement_period_conflict", "Der Abrechnungszeitraum überschneidet eine finalisierte Abrechnung dieses Mietvertrags. Bitte prüfen Sie den Zeitraum."],
  [409, "SCOPE_INPUTS_UNCLASSIFIED", "Finanzdaten haben noch keinen Abrechnungskreis. Bitte prüfen Sie den Bestand unter „Berechtigungen“."],
  [409, "SCOPE_ACCOUNT_UNCLASSIFIED", "Bankkonten haben noch keinen Abrechnungskreis. Bitte prüfen Sie die Zuordnung unter „Bankkonten“."],
  [409, undefined, fallback],
  [404, undefined, fallback],
  [422, undefined, fallback],
  [422, "unknown_refusal", fallback],
  [500, "correction_group_stale", fallback],
] as const;

it.each(refusalCases)("translates status %s and code %s on both group routes", async (status, code, expected) => {
  const raw = "Internal backend error: technical detail 123";
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValueOnce(new ApiError(status, raw, code));
  check();
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(screen.queryByText(raw)).not.toBeInTheDocument();
  expect(finish()).toBeDisabled();
  check();
  await screen.findByRole("table");
  vi.mocked(api.finalizeSettlementCorrectionGroup).mockRejectedValueOnce(new ApiError(status, raw, code));
  fireEvent.click(finish());
  expect(await screen.findByRole("alert")).toHaveTextContent(expected);
  expect(screen.queryByText(raw)).not.toBeInTheDocument();
  expect(screen.getAllByDisplayValue("80,00")).toHaveLength(2);
  expect(finish()).toBeDisabled();
});

it("preselects only connected corrections of the same mandate and caps the group at ten", async () => {
  const extras = { manual_amounts: [manual], external_amounts: [], unit_metrics: [] };
  const linked = Array.from({ length: 10 }, (_, index) => ({ ...run, id: "linked-" + index, extra_inputs: extras }));
  const unrelated = { ...run, id: "unrelated", extra_inputs: { ...extras, manual_amounts: [{ ...manual, cost_entry_id: "other" }] } };
  const otherMandate = { ...run, id: "other-mandate", management_mandate_id: "elsewhere", extra_inputs: extras };
  const candidates = [{ ...run, extra_inputs: extras }, unrelated, otherMandate, ...linked];
  vi.mocked(api.listSettlements).mockResolvedValue(candidates.flatMap(item => [
    item, { ...item, id: "old-" + item.id, status: "finalized" as const, superseded_by_id: item.id },
  ]));
  render(<MemoryRouter><SettlementCorrectionGroup run={run} label={item => item.id} notice="GoBD"
    costs={[{ id: "c", tenant_distribution_key: "MANUELLER_BETRAG", service_period_from: run.period_start,
      service_period_to: run.period_end } as CostEntry]} costLabel={() => "Gartenpflege"}
    manual={[{ ...manual, amount: "80,00" }]} external={[]} onSuccess={vi.fn()} /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Korrekturen gemeinsam finalisieren"));
  expect(screen.getAllByRole("group")).toHaveLength(10);
  expect(screen.queryByRole("group", { name: "unrelated" })).not.toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "other-mandate" })).not.toBeInTheDocument();
  expect(screen.getByText(/höchstens zehn/)).toBeVisible();
});

it("sends only the edited unit amounts so the server keeps saved amounts for other units", async () => {
  await open();
  fireEvent.change(screen.getAllByRole("textbox")[0], { target: { value: "75,00" } });
  check();
  expect(api.previewSettlementCorrectionGroup).toHaveBeenCalledWith({ members: [
    { run_id: "a", manual_amounts: [{ ...manual, amount: "75.00" }], external_amounts: [] },
    { run_id: "b", manual_amounts: [manual], external_amounts: [] },
  ] });
});

it("connects adjacent lease periods through saved inputs on confirmed cost versions", async () => {
  const first = { ...run, period_end: "2025-06-30" };
  const second = { ...run, id: "b", period_start: "2025-07-01" };
  const extra = (cost_entry_id: string) => ({
    manual_amounts: [{ ...manual, cost_entry_id }], external_amounts: [], unit_metrics: [],
  });
  vi.mocked(api.listSettlements).mockResolvedValue([
    first, second,
    { ...first, id: "old-a", status: "finalized", superseded_by_id: "a", extra_inputs: extra("previous-cost") },
    { ...second, id: "old-b", status: "finalized", superseded_by_id: "b", extra_inputs: extra("c") },
  ]);
  const cost = { id: "c", tenant_distribution_key: "MANUELLER_BETRAG", counted_entry_id: "c",
    service_period_from: run.period_start, service_period_to: run.period_end } as CostEntry;
  render(<MemoryRouter><SettlementCorrectionGroup run={first} label={item => item.id} notice="GoBD"
    costs={[cost, { ...cost, id: "previous-cost" }]} costLabel={() => "Gartenpflege"}
    manual={[{ ...manual, amount: "80,00" }]} external={[]} onSuccess={vi.fn()} /></MemoryRouter>);
  fireEvent.click(await screen.findByText("Korrekturen gemeinsam finalisieren"));
  expect(screen.getByRole("group", { name: "b" })).toBeVisible();
  expect(screen.getAllByRole("textbox")).toHaveLength(2);
});

it.each([true, false])("only shows a listing failure on a correction (%s)", async correction => {
  vi.mocked(api.listSettlements).mockRejectedValue(new Error("load failed"));
  render(<MemoryRouter><SettlementCorrectionGroup
    run={correction ? { ...run, delete_restriction: { code: "SETTLEMENT_DELETE_CORRECTION", message: "" } } : run}
    label={item => item.id} notice="GoBD" costs={[]} costLabel={() => ""} manual={[]} external={[]} onSuccess={vi.fn()}
  /></MemoryRouter>);
  if (correction) expect(await screen.findByRole("alert")).toHaveTextContent("Weitere Korrekturen konnten nicht geladen werden.");
  else {
    await vi.waitFor(() => expect(api.listSettlements).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  }
});

it("restores a removed draft with its edits and requires another preview", async () => {
  await open();
  fireEvent.change(screen.getAllByRole("textbox")[1], { target: { value: "75,00" } });
  check();
  await screen.findByRole("table");
  fireEvent.click(screen.getByText("Entfernen"));
  expect(screen.getByText("Gemeinsam prüfen")).toBeDisabled();
  fireEvent.click(screen.getByText("Rückgängig"));
  expect(screen.getByDisplayValue("75,00")).toBeVisible();
  expect(screen.getByText("Gemeinsam prüfen")).toBeEnabled();
  expect(finish()).toBeDisabled();
});

it("associates a missing amount message with each blank input", async () => {
  await open();
  const inputs = screen.getAllByRole("textbox");
  for (const input of inputs) fireEvent.change(input, { target: { value: "" } });
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422, "raw",
    "correction_group_direct_amount_required", undefined, { settlement_run_id: "a", cost_entry_id: "c" }));
  check();
  await screen.findAllByRole("alert");
  for (const input of inputs) {
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription(missingAmount);
  }
  expect(screen.getAllByText(missingAmount)).toHaveLength(2);
  fireEvent.change(inputs[0], { target: { value: "80,00" } });
  expect(inputs[1]).toHaveAccessibleDescription(missingAmount);
});

it("states a data basis refusal only once without marking an amount", async () => {
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422, "raw",
    "financial_inputs_incomplete", undefined, { settlement_run_id: "a" }));
  check();
  expect(await screen.findAllByText(/Datengrundlage ist unvollständig/)).toHaveLength(1);
  expect(screen.getAllByRole("textbox")[0]).not.toHaveAttribute("aria-invalid", "true");
});

it("links the standing statement of the same flat and manual cost before its correction exists", async () => {
  const extra_inputs = { manual_amounts: [manual], external_amounts: [], unit_metrics: [] };
  const old = { ...run, status: "finalized" as const, extra_inputs };
  vi.mocked(api.listSettlements).mockResolvedValue([run, { ...old, id: "original", superseded_by_id: run.id },
    { ...old, id: "other", lease_agreement_id: "lease-b" }, { ...old, id: "same-lease" }, { ...old, id: "elsewhere", unit_id: "v" }, { ...old, id: "foreign", management_mandate_id: "x" }]);
  render(<MemoryRouter><SettlementCorrectionGroup run={run} label={item => item.id} notice="GoBD"
    costs={[]} costLabel={() => "Gartenpflege"} manual={[]} external={[]} onSuccess={vi.fn()} /></MemoryRouter>);
  expect(await screen.findByRole("link")).toHaveAttribute("href", "/abrechnungen/other");
  expect(screen.getByRole("link").closest("p")).toHaveClass("settlement-correction-hint");
});

it("identifies the member once when a supplied amount does not cover the required period", async () => {
  await open();
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422, "raw",
    "correction_group_direct_amount_required", undefined, { settlement_run_id: "b", cost_entry_id: "c" }));
  check();
  expect(await screen.findByRole("alert")).toHaveTextContent(`b · Manueller Betrag · Gartenpflege: ${missingAmount}`);
  expect(screen.getAllByRole("textbox")[1]).toHaveAttribute("aria-invalid", "true");
});

it("keeps a nonblank rejected amount visible alongside another blank field", async () => {
  await open();
  const inputs = screen.getAllByRole("textbox");
  fireEvent.change(inputs[0], { target: { value: "" } });
  vi.mocked(api.previewSettlementCorrectionGroup).mockRejectedValue(new ApiError(422, "raw",
    "correction_group_direct_amount_required", undefined, { settlement_run_id: "b", cost_entry_id: "c" }));
  check();
  await screen.findAllByRole("alert");
  expect(inputs[0]).toHaveAccessibleDescription(missingAmount);
  expect(inputs[1]).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText(`b · Manueller Betrag · Gartenpflege: ${missingAmount}`)).toBeVisible();
});

it("counts one finalized correction in the singular and lets a long name break", () => {
  const name = "OBJEKT" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ".repeat(3);
  render(<MemoryRouter><CorrectionGroupSuccess runs={[run]} label={() => name} /></MemoryRouter>);
  expect(screen.getByText("1 Korrektur finalisiert.")).toBeVisible();
  expect(screen.getByText(name, { selector: ".breakable-token" })).toBeVisible();
});
