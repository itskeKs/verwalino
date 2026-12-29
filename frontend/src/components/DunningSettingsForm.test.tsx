import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { getDunningSettings, saveDunningSettings } from "../api/endpoints";
import { DunningSettingsForm } from "./DunningSettingsForm";

vi.mock("../api/endpoints", () => ({ getDunningSettings: vi.fn(), saveDunningSettings: vi.fn() }));

const NOTICE = /Der amtliche Basiszinssatz ist nur bis 31\.12\.2026 hinterlegt\./;

function settings(covered: string | null) {
  return {
    fee_level_1: "0.00", fee_level_2: "2.50", fee_level_3: "2.50",
    default_interest_enabled: false, base_rate_covered_until: covered,
  };
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(new Date("2026-11-08T12:00:00"));
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.mocked(getDunningSettings).mockReset();
  vi.mocked(saveDunningSettings).mockReset();
});

it("warns administrators once fewer than 60 days of base-rate coverage remain", async () => {
  vi.mocked(getDunningSettings).mockResolvedValue(settings("2026-12-31"));
  render(<DunningSettingsForm editable />);
  expect(await screen.findByText(
    "Der amtliche Basiszinssatz ist nur bis 31.12.2026 hinterlegt. " +
    "Mahnungen mit Verzugszinsen sind danach erst mit dem nächsten Update möglich.",
  )).toBeInTheDocument();
});

it("starts the warning exactly 60 days before the covered-until date", async () => {
  vi.setSystemTime(new Date("2026-11-01T12:00:00"));
  vi.mocked(getDunningSettings).mockResolvedValue(settings("2026-12-31"));
  render(<DunningSettingsForm editable />);
  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
});

it("stays silent while more than 60 days remain covered", async () => {
  vi.setSystemTime(new Date("2026-10-31T12:00:00"));
  vi.mocked(getDunningSettings).mockResolvedValue(settings("2026-12-31"));
  render(<DunningSettingsForm editable />);
  await screen.findByLabelText("Mahngebühr Stufe 1 (EUR)");
  expect(screen.queryByText(/Basiszinssatz/)).toBeNull();
});

it("keeps warning after the stored table has ended", async () => {
  vi.setSystemTime(new Date("2027-01-15T12:00:00"));
  vi.mocked(getDunningSettings).mockResolvedValue(settings("2026-12-31"));
  render(<DunningSettingsForm editable />);
  expect(await screen.findByText(NOTICE)).toBeInTheDocument();
});

it("renders no warning when the table reports no coverage end", async () => {
  vi.mocked(getDunningSettings).mockResolvedValue(settings(null));
  render(<DunningSettingsForm editable />);
  await screen.findByLabelText("Mahngebühr Stufe 1 (EUR)");
  expect(screen.queryByText(/Basiszinssatz/)).toBeNull();
});

it("saves the policy without the read-only coverage field and keeps the warning", async () => {
  vi.mocked(getDunningSettings).mockResolvedValue(settings("2026-12-31"));
  vi.mocked(saveDunningSettings).mockResolvedValue({
    fee_level_1: "0.00", fee_level_2: "2.50", fee_level_3: "2.50", default_interest_enabled: false,
  });
  render(<DunningSettingsForm editable />);
  fireEvent.submit((await screen.findByLabelText("Mahngebühr Stufe 1 (EUR)")).closest("form")!);
  await screen.findByText("Mahneinstellungen gespeichert.");
  expect(vi.mocked(saveDunningSettings)).toHaveBeenCalledWith({
    fee_level_1: "0.00", fee_level_2: "2.50", fee_level_3: "2.50", default_interest_enabled: false,
  });
  expect(screen.getByText(NOTICE)).toBeInTheDocument();
});

it("opens the stored fees in German notation and sends the typed ones as decimals", async () => {
  vi.mocked(getDunningSettings).mockResolvedValue({ ...settings(null), fee_level_2: "1250.50" });
  vi.mocked(saveDunningSettings).mockImplementation(async body => ({ ...body, base_rate_covered_until: null }));
  render(<DunningSettingsForm editable />);
  expect(await screen.findByLabelText("Mahngebühr Stufe 1 (EUR)")).toHaveValue("0,00");
  expect(screen.getByLabelText("Mahngebühr Stufe 2 (EUR)")).toHaveValue("1.250,50");
  fireEvent.change(screen.getByLabelText("Mahngebühr Stufe 2 (EUR)"), { target: { value: "1.200,00" } });
  fireEvent.change(screen.getByLabelText("Mahngebühr Stufe 3 (EUR)"), { target: { value: "5,5" } });
  fireEvent.submit(screen.getByLabelText("Mahngebühr Stufe 1 (EUR)").closest("form")!);
  await screen.findByText("Mahneinstellungen gespeichert.");
  expect(vi.mocked(saveDunningSettings)).toHaveBeenCalledWith({ fee_level_1: "0.00", fee_level_2: "1200.00", fee_level_3: "5.50", default_interest_enabled: false });
  expect(screen.getByLabelText("Mahngebühr Stufe 2 (EUR)")).toHaveValue("1.200,00");
  expect(screen.getByLabelText("Mahngebühr Stufe 3 (EUR)")).toHaveValue("5,50");
});

it("keeps a typed thousands dot in the field while the user types", async () => {
  vi.mocked(getDunningSettings).mockResolvedValue(settings(null));
  render(<DunningSettingsForm editable />);
  const field = await screen.findByLabelText("Mahngebühr Stufe 3 (EUR)");
  fireEvent.change(field, { target: { value: "1.2" } });
  expect(field).toHaveValue("1.2");
});

it.each(["1.200", "abc", "-1,00", "2,5x"])("refuses the fee %s, names the field, keeps the text and sends nothing", async typed => {
  vi.mocked(getDunningSettings).mockResolvedValue(settings(null));
  render(<DunningSettingsForm editable />);
  const field = await screen.findByLabelText("Mahngebühr Stufe 2 (EUR)");
  fireEvent.change(field, { target: { value: typed } });
  fireEvent.submit(field.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("Mahngebühr Stufe 2 (EUR): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(field).toHaveValue(typed);
  expect(vi.mocked(saveDunningSettings)).not.toHaveBeenCalled();
});

it("names an unreachable server in German, when reading and when saving", async () => {
  const { api } = await vi.importActual<typeof import("../api/client")>("../api/client");
  const unreachable = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  vi.mocked(getDunningSettings).mockImplementationOnce(() => api.get("/api/dunning/settings")).mockResolvedValue(settings(null));
  vi.mocked(saveDunningSettings).mockImplementation(body => api.put("/api/dunning/settings", body));
  render(<DunningSettingsForm editable />);
  expect(await screen.findByRole("alert")).toHaveTextContent(unreachable);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  fireEvent.submit((await screen.findByLabelText("Mahngebühr Stufe 1 (EUR)")).closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent(unreachable);
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  vi.unstubAllGlobals();
});
