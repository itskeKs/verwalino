import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { AssetReportsPage } from "./AssetReportsPage";

const wegProperty = { id: "prop-weg", name: "WEG Musterhaus", management_type: "WEG" };
const mietProperty = { id: "prop-miet", name: "Mietshaus", management_type: "MIET" };
const run = { id: "run-1", property_id: "prop-weg", period_start: "2025-01-01", period_end: "2025-12-31", status: "draft" };

function mockLoad(runs: unknown[] = [run], properties: unknown[] = [wegProperty, mietProperty]) {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/weg-settlements?run_type=VERMOEGENSBERICHT") return runs as never;
    if (path === "/api/properties") return properties as never;
    if (String(path).startsWith("/api/accounting-scopes/")) return { items: [], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/vermoegensberichte"]}>
      <Routes>
        <Route path="/vermoegensberichte" element={<AssetReportsPage />} />
        <Route path="/vermoegensberichte/:id" element={<p>Detailseite</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("creates an asset report for a WEG property and navigates to its detail", async () => {
  mockLoad();
  const post = vi.spyOn(api, "post").mockResolvedValue({ id: "run-new" } as never);
  renderPage();
  await screen.findByRole("link", { name: "Details" });
  expect(screen.getByText("WEG Musterhaus")).toBeVisible();
  expect(screen.getByText("Entwurf")).toBeVisible();

  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Vermögensbericht" }));
  const select = screen.getByRole("combobox", { name: "WEG-Objekt *" });
  expect(nativeSelect(select)).toHaveTextContent("WEG Musterhaus (WEG)");
  expect(nativeSelect(select)).not.toHaveTextContent("Mietshaus");
  chooseOption(select, "prop-weg");
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2025-01-01" } });
  fireEvent.change(screen.getByLabelText("Stichtag (bis) *"), { target: { value: "2025-12-31" } });
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));

  expect(await screen.findByText("Detailseite")).toBeVisible();
  expect(post).toHaveBeenCalledWith("/api/weg-settlements/asset-reports", {
    property_id: "prop-weg", period_start: "2025-01-01", period_end: "2025-12-31", accounting_scope_id: null,
  });
});

it("shows the server error and stays on the page when creating fails", async () => {
  mockLoad([]);
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(400, "Der Zeitraum überschneidet sich mit einem bestehenden Bericht."));
  renderPage();
  await screen.findByText("Keine Vermögensberichte vorhanden.");

  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Vermögensbericht" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "prop-weg");
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));

  expect(await screen.findByText("Der Zeitraum überschneidet sich mit einem bestehenden Bericht.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Anlegen" })).toBeEnabled();
  expect(screen.queryByText("Detailseite")).not.toBeInTheDocument();
});

it("says in German that the server could not be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    renderPage();
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("asks for the property without dashes, breaks a long name and names an unknown status in German", async () => {
  const name = "W".repeat(60);
  mockLoad([{ ...run, status: "archived" }], [{ ...wegProperty, name }]);
  const view = renderPage();
  await screen.findByRole("link", { name: "Details" });
  expect(view.container.querySelector("td[data-label=Objekt] .breakable-token")).toHaveTextContent(name);
  expect(view.container.querySelector("td[data-label=Status]")).toHaveTextContent("Unbekannter Status");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Vermögensbericht" }));
  expect(nativeSelect(screen.getByRole("combobox", { name: "WEG-Objekt *" })).options[0].text).toBe("Objekt wählen");
});

it("shows a refused end date under „Stichtag (bis)“ until a date is changed", async () => {
  mockLoad([]);
  const message = "„Stichtag (bis)“ darf nicht vor „Zeitraum von“ liegen.";
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(422, message, "asset_report_period_reversed", undefined,
    { code: "asset_report_period_reversed", field: "period_end", message }));
  renderPage();
  fireEvent.click(await screen.findByRole("button", { name: "+ Neuer Vermögensbericht" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "prop-weg");
  const end = screen.getByLabelText("Stichtag (bis) *");
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-01-01" } });
  fireEvent.change(end, { target: { value: "2025-12-31" } });
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));

  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  expect(end).toHaveAttribute("aria-invalid", "true");
  expect(end).toHaveAccessibleDescription(message);
  fireEvent.change(end, { target: { value: "2026-12-31" } });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(end).toHaveAttribute("aria-invalid", "false");
});
