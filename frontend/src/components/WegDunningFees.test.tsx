import { dateValue } from "../test/date";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import * as endpoints from "../api/endpoints";
import { ApiError } from "../api/client";
import { WegDunningFees } from "./WegDunningFees";

vi.mock("../api/endpoints", async importOriginal => ({
  ...await importOriginal<typeof endpoints>(),
  getWegDunningFees: vi.fn(), saveWegDunningFees: vi.fn(),
}));

afterEach(cleanup);
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(endpoints.getWegDunningFees).mockResolvedValue([]);
});

const amount2 = () => screen.findByLabelText("Gebühr Stufe 2 – Mahnung (EUR)");
const date2 = () => screen.getByLabelText("Beschluss vom (Stufe 2)");
const submit = () => fireEvent.submit(screen.getByRole("button", { name: "Mahngebühren speichern" }).closest("form")!);

it("says that a property without a held fee charges its owners nothing and that the settings are for tenants", async () => {
  render(<WegDunningFees propertyId="property" canEdit />);
  await amount2();
  expect(screen.getByText(/keine Mahngebühr \(0,00 €\)/)).toBeVisible();
  expect(screen.getByText(/Mahneinstellungen gelten nur für Mieter/)).toBeVisible();
  expect(endpoints.getWegDunningFees).toHaveBeenCalledWith("property");
});

it("shows the held fees with their amounts and dates, and a fee of 0,00 as a figure with its date", async () => {
  vi.mocked(endpoints.getWegDunningFees).mockResolvedValue([
    { level: 1, amount: "0.00", resolved_on: "2026-03-10" }, { level: 2, amount: "1250.50", resolved_on: "2026-03-12" }]);
  render(<WegDunningFees propertyId="property" canEdit />);
  expect(await amount2()).toHaveValue("1.250,50");
  expect(dateValue(date2())).toBe("2026-03-12");
  expect(screen.getByLabelText("Gebühr Stufe 1 – Zahlungserinnerung (EUR)")).toHaveValue("0,00");
  expect(dateValue(screen.getByLabelText("Beschluss vom (Stufe 1)"))).toBe("2026-03-10");
  expect(screen.getByLabelText("Gebühr Stufe 3 – Letzte Mahnung (EUR)")).toHaveValue("");
});

it("saves the typed amount as an API decimal with its date, only for the levels that were filled", async () => {
  vi.mocked(endpoints.saveWegDunningFees).mockResolvedValue([{ level: 2, amount: "5.00", resolved_on: "2026-03-12" }]);
  render(<WegDunningFees propertyId="property" canEdit />);
  fireEvent.change(await amount2(), { target: { value: "5,00" } });
  fireEvent.change(date2(), { target: { value: "2026-03-12" } });
  submit();
  expect(await screen.findByText("Mahngebühren gespeichert.")).toBeVisible();
  expect(endpoints.saveWegDunningFees).toHaveBeenCalledWith("property", [{ level: 2, amount: "5.00", resolved_on: "2026-03-12" }]);
  expect(await amount2()).toHaveValue("5,00");
});

it.each([
  ["-1,00", "2026-03-12", /Gebühr Stufe 2: Bitte eine nichtnegative Zahl wie 1\.234,56 mit höchstens zwei Nachkommastellen eingeben\./],
  ["5,001", "2026-03-12", /Gebühr Stufe 2: Bitte eine nichtnegative Zahl/],
  ["5,00", "", /Stufe 2: Bitte das Datum des Eigentümerbeschlusses angeben\./],
  ["", "2026-03-12", /Gebühr Stufe 2: Bitte eine nichtnegative Zahl/],
])("sends nothing and keeps the input for the amount %j and the date %j", async (amount, day, message) => {
  render(<WegDunningFees propertyId="property" canEdit />);
  fireEvent.change(await amount2(), { target: { value: amount } });
  fireEvent.change(date2(), { target: { value: day } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(endpoints.saveWegDunningFees).not.toHaveBeenCalled();
  expect(await amount2()).toHaveValue(amount);
});

it("refuses to empty a held fee, because only a change is possible", async () => {
  vi.mocked(endpoints.getWegDunningFees).mockResolvedValue([{ level: 2, amount: "5.00", resolved_on: "2026-03-12" }]);
  render(<WegDunningFees propertyId="property" canEdit />);
  fireEvent.change(await amount2(), { target: { value: "" } });
  fireEvent.change(date2(), { target: { value: "" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("Stufe 2: Eine hinterlegte Gebühr lässt sich ändern, zum Beispiel auf 0,00 €, aber nicht leeren.");
  expect(endpoints.saveWegDunningFees).not.toHaveBeenCalled();
});

it("shows the German refusal of the server and keeps what was typed", async () => {
  vi.mocked(endpoints.saveWegDunningFees).mockRejectedValue(new ApiError(422, "Mahnstufe: Bitte 1, 2 oder 3 angeben."));
  render(<WegDunningFees propertyId="property" canEdit />);
  fireEvent.change(await amount2(), { target: { value: "5,00" } });
  fireEvent.change(date2(), { target: { value: "2026-03-12" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent("Mahnstufe: Bitte 1, 2 oder 3 angeben.");
  expect(await amount2()).toHaveValue("5,00");
});

it("offers a reader the held fees without a way to change them", async () => {
  vi.mocked(endpoints.getWegDunningFees).mockResolvedValue([{ level: 2, amount: "5.00", resolved_on: "2026-03-12" }]);
  render(<WegDunningFees propertyId="property" canEdit={false} />);
  expect(await amount2()).toHaveAttribute("readonly");
  expect(date2()).toHaveAttribute("readonly");
  expect(date2()).toHaveValue("12.03.2026");
  expect(screen.queryByRole("button", { name: "Kalender öffnen" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Mahngebühren speichern" })).toBeNull();
});

it("offers to reload when the fees cannot be read", async () => {
  vi.mocked(endpoints.getWegDunningFees).mockRejectedValueOnce(new ApiError(500, "Serverfehler")).mockResolvedValue([]);
  render(<WegDunningFees propertyId="property" canEdit />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Serverfehler");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  await amount2();
  expect(endpoints.getWegDunningFees).toHaveBeenCalledTimes(2);
});

it.each(["Schließen", "the next edit"])("closes the save confirmation by %s", async way => {
  vi.mocked(endpoints.saveWegDunningFees).mockResolvedValue([{ level: 2, amount: "5.00", resolved_on: "2026-03-12" }]);
  render(<WegDunningFees propertyId="property" canEdit />);
  fireEvent.change(await amount2(), { target: { value: "5,00" } });
  fireEvent.change(date2(), { target: { value: "2026-03-12" } });
  submit();
  expect(await screen.findByText("Mahngebühren gespeichert.")).toBeVisible();
  if (way === "Schließen") fireEvent.click(screen.getByRole("button", { name: "Schließen" }));
  else fireEvent.input(await amount2(), { target: { value: "6,00" } });
  await waitFor(() => expect(screen.queryByText("Mahngebühren gespeichert.")).toBeNull());
});

it("names an unreachable server in German, when reading and when saving", async () => {
  const { api } = await vi.importActual<typeof import("../api/client")>("../api/client");
  const unreachable = "Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.";
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  vi.mocked(endpoints.getWegDunningFees).mockImplementationOnce(() => api.get("/api/properties/property/dunning-fees"));
  vi.mocked(endpoints.saveWegDunningFees).mockImplementation(() => api.put("/api/properties/property/dunning-fees", []));
  render(<WegDunningFees propertyId="property" canEdit />);
  expect(await screen.findByRole("alert")).toHaveTextContent(unreachable);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  fireEvent.change(await amount2(), { target: { value: "5,00" } });
  fireEvent.change(date2(), { target: { value: "2026-03-12" } });
  submit();
  expect(await screen.findByRole("alert")).toHaveTextContent(unreachable);
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  vi.unstubAllGlobals();
});
