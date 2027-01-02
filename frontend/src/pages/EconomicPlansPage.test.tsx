import { dateValue, typeDate } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { AuthCtx } from "../auth/useAuth";
import type { LoginResponse, Property } from "../api/types";
import { EconomicPlansPage } from "./EconomicPlansPage";

afterEach(() => { cleanup(); sessionStorage.clear(); vi.restoreAllMocks(); });

const SESSION_A: LoginResponse = { user_id: "user-a", organization_id: "org-a", role: "ADMIN" };

function renderPage(session: LoginResponse = SESSION_A) {
  return render(
    <AuthCtx.Provider value={{ loading: false, session, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
      <MemoryRouter><EconomicPlansPage /></MemoryRouter>
    </AuthCtx.Provider>,
  );
}

it("explicitly labels the WEG property select without including property options", async () => {
  const property: Property = { id: "property-weg", name: "WEG Haus", street: "Weg 1", zip_code: "10115", city: "Berlin", management_type: "WEG", fiscal_year_start_month: 1, mea_denominator: 1000, mea_scale_status: "CONFIRMED" };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [property] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  const select = screen.getByRole("combobox", { name: "WEG-Objekt *" });
  expect(select).toHaveAttribute("aria-label", "WEG-Objekt *");
  expect(select).toHaveAccessibleName("WEG-Objekt *");
  expect(nativeSelect(select)).toHaveTextContent("WEG Haus (WEG)");
  chooseOption(select, property.id);
  expect(nativeSelect(select)).toHaveValue(property.id);
});

it("prefills property periods and refreshes them when the start year changes", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [{ id: "april", name: "Aprilhaus", management_type: "WEG", fiscal_year_start_month: 4 }] as never;
    if (path.includes("/settlement-periods")) {
      const year = Number(new URL(path, "http://local").searchParams.get("year"));
      return [{ year, label: `${year}/${year + 1}`, period_start: `${year}-04-01`, period_end: `${year + 1}-03-31` }] as never;
    }
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  fireEvent.change(screen.getByLabelText("Wirtschaftsjahr *"), { target: { value: "2025" } });
  await screen.findByRole("option", { hidden: true, name: "2025/2026" });
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2025-04-01");
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2026-03-31");
});

it("keeps dates that still fit the offered period when the property changes", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [
      { id: "april", name: "Aprilhaus", management_type: "WEG", fiscal_year_start_month: 4 },
      { id: "april2", name: "Zweithaus", management_type: "WEG", fiscal_year_start_month: 4 },
    ] as never;
    if (path.includes("/settlement-periods")) return [{ year: 2026, label: "2026/2027", period_start: "2026-04-01", period_end: "2027-03-31" }] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  await waitFor(() => expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-04-01"));
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: "2026-06-01" } });
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april2");
  expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-06-01");
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2027-03-31");
});

it("restores the form draft after leaving and returning to the page", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  const first = renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "3000.00" } });
  first.unmount();
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("3000.00");
});

it("does not restore a draft written by another account", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  sessionStorage.setItem("economic-plan-form-draft", JSON.stringify({
    identity: "org-b:user-b",
    form: { property_id: "foreign-property", plan_year: 2026, period_start: "", period_end: "", reserve_contribution_total: "9999.00", monthly_due_day: 1 },
    showForm: true,
  }));
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  expect(screen.queryByLabelText("Rücklagenzuführung (Jahr)")).not.toBeInTheDocument();
});

it("keeps the amount and sets the offered period when the amount is typed before the object is chosen", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [{ id: "april", name: "Aprilhaus", management_type: "WEG", fiscal_year_start_month: 4 }] as never;
    if (path.includes("/settlement-periods")) return [{ year: 2026, label: "2026/2027", period_start: "2026-04-01", period_end: "2027-03-31" }] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "3000.00" } });
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  await waitFor(() => expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2026-04-01"));
  expect(dateValue(screen.getByLabelText("Zeitraum bis *"))).toBe("2027-03-31");
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("3000.00");
});

it("resets the form when starting a new plan even with a restored draft", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  const first = renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "3000.00" } });
  first.unmount();
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("3000.00");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("0,00");
});

it("discards the draft when the form is cancelled", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  const first = renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "3000.00" } });
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  first.unmount();
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  expect(screen.queryByLabelText("Rücklagenzuführung (Jahr)")).not.toBeInTheDocument();
});

it.each([
  ["midyear scope", "2025-07-01", "2026-03-31"],
  ["gap-closing transition", "2025-01-01", "2025-03-31"],
])("submits editable offered dates for a %s", async (_case, start, end) => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [{ id: "april", name: "Aprilhaus", management_type: "WEG", fiscal_year_start_month: 4 }] as never;
    if (path.includes("/settlement-periods")) return [{ year: 2025, label: "2025/2026", period_start: "2025-04-01", period_end: "2026-03-31" }] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  vi.spyOn(api, "post").mockResolvedValue({ id: "new-plan" });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  await waitFor(() => expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2025-04-01"));
  expect(screen.getByLabelText("Zeitraum von *")).not.toHaveAttribute("readonly");
  expect(screen.getByLabelText("Zeitraum bis *")).not.toHaveAttribute("readonly");
  fireEvent.change(screen.getByLabelText("Zeitraum von *"), { target: { value: start } });
  fireEvent.change(screen.getByLabelText("Zeitraum bis *"), { target: { value: end } });
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungszeitraum" }))).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith("/api/economic-plans", expect.objectContaining({
    property_id: "april", period_start: start, period_end: end,
  })));
});

async function fillNewPlan() {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [] as never;
    if (path === "/api/properties") return [{ id: "april", name: "Aprilhaus", management_type: "WEG", fiscal_year_start_month: 4 }] as never;
    if (path.includes("/settlement-periods")) return [{ year: 2025, label: "2025/2026", period_start: "2025-04-01", period_end: "2026-03-31" }] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(path);
  });
  const post = vi.spyOn(api, "post").mockResolvedValue({ id: "new-plan" });
  renderPage();
  await screen.findByText("Keine Wirtschaftspläne vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  chooseOption(screen.getByRole("combobox", { name: "WEG-Objekt *" }), "april");
  await waitFor(() => expect(dateValue(screen.getByLabelText("Zeitraum von *"))).toBe("2025-04-01"));
  return post;
}

it.each([["6.000,00", "6000.00"], ["0,00", "0.00"], ["1200,00", "1200.00"], ["1200.00", "1200.00"], ["", "0.00"]])(
  "sends the reserve contribution typed as %j as %s", async (typed, sent) => {
    const post = await fillNewPlan();
    fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: typed } });
    fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/economic-plans", expect.objectContaining({ reserve_contribution_total: sent })));
  });

it("keeps a reserve contribution that is no amount, names the field in German and sends nothing", async () => {
  const post = await fillNewPlan();
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "6.000,0x" } });
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  expect(await screen.findByText("Rücklagenzuführung (Jahr): Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.")).toBeVisible();
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("6.000,0x");
  expect(post).not.toHaveBeenCalled();
});

it.each([
  [new ApiError(404, "Wirtschaftspläne konnten nicht geladen werden."), "Wirtschaftspläne konnten nicht geladen werden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert."],
  [new Error("Synthetic network failure"), "Synthetic network failure"],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    renderPage();
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});

it("right-aligns the Rücklage heading with its amounts", async () => {
  const plan = { id: "plan-1", organization_id: "org-a", property_id: "property-weg", management_mandate_id: null, plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31",
    monthly_due_day: 1, reserve_contribution_total: "3000.00", status: "DRAFT", snapshot_sha256: null, engine_version: "m4.0.0", finalized_at: null, finalized_by: null, superseded_by_id: null, lines: [] };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [plan] as never;
    if (path === "/api/properties") return [] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  renderPage();
  const amount = await screen.findByRole("cell", { name: "3.000,00 €" });
  expect(amount).toHaveClass("numeric");
  expect(screen.getByRole("columnheader", { name: "Rücklage" })).toHaveClass("numeric");
});

it("says in German that the server could not be reached on the plan list", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    renderPage();
    expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent("Der Server ist nicht erreichbar.");
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("asks for the property without dashes, breaks a long name and names an unknown status in German", async () => {
  const name = "E".repeat(60);
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [{ id: "plan", property_id: "p", plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31", reserve_contribution_total: "0.00", status: "archived" }] as never;
    if (path === "/api/properties") return [{ id: "p", name, management_type: "WEG", fiscal_year_start_month: 1 }] as never;
    if (path.startsWith("/api/accounting-scopes/page?")) return { items: [], next_cursor: null } as never;
    return [] as never;
  });
  const view = renderPage();
  await screen.findByRole("link", { name: "Details" });
  const cells = view.container.querySelectorAll("tbody td");
  expect(cells[1].querySelector(".breakable-token")).toHaveTextContent(name);
  expect(view.container.querySelector(".cell-name")).toBeNull();
  expect(cells[4]).toHaveTextContent("Unbekannter Status");
  fireEvent.click(screen.getByRole("button", { name: "+ Neuer Wirtschaftsplan" }));
  expect(nativeSelect(screen.getByRole("combobox", { name: "WEG-Objekt *" })).options[0].text).toBe("Objekt wählen");
});

it.each([
  [null, ["a", "c", "b", "legacy"]],
  ["x", ["a", "c"]],
  ["y", ["b"]],
  ["z", []],
] as const)("names only matching plans before submission for scope %s", async (scope, ids) => {
  const period = { period_start: "2026-01-01", period_end: "2026-12-31" };
  const form = { ...period, property_id: "p", accounting_scope_id: scope, plan_year: 2026 };
  const plan = { ...form, status: "draft", reserve_contribution_total: "0.00" };
  sessionStorage.setItem("economic-plan-form-draft", JSON.stringify({ identity: "org-a:user-a", form, showForm: true }));
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans") return [
      { ...plan, id: "a", accounting_scope_id: "x", status: "finalized" },
      { ...plan, id: "c", accounting_scope_id: "x" },
      { ...plan, id: "b", accounting_scope_id: "y" },
      { ...plan, id: "legacy", accounting_scope_id: null },
      { ...plan, id: "other", property_id: "other" },
      { ...plan, id: "short", period_end: "2026-06-30" },
    ] as never;
    if (path === "/api/properties") return [{ id: "p", name: "Haus", management_type: "WEG" }] as never;
    if (path.includes("/settlement-periods")) return [{ ...period, year: 2026, label: "2026" }] as never;
    if (path.includes("/page?")) return { items: [], next_cursor: null } as never;
    return { id: scope, property_id: "p", scope_type: "WEG", label: "Haus" } as never;
  });
  const post = vi.spyOn(api, "post").mockResolvedValue({ id: "new" });
  renderPage();
  await screen.findAllByText("Details");
  const links = () => screen.queryAllByRole("link", { name: /^Wirtschaftsplan 2026/ });
  expect(links().map(link => link.getAttribute("href"))).toEqual(ids.map(id => "/wirtschaftsplaene/" + id));
  expect(!!screen.queryByText(/Einen finalisierten Wirtschaftsplan ändern/)).toBe(ids[0] === "a");
  if (ids.length) {
    expect(screen.getByText(/Für den Zeitraum 01.01.2026 bis 31.12.2026/)).toHaveTextContent(
      ids.length === 1 ? "einen Wirtschaftsplan:" : `${ids.length} Wirtschaftspläne:`);
    expect(links()[0]).toHaveTextContent(ids[0] === "a" ? "(Finalisiert)" : "(Entwurf)");
  }
  typeDate(screen.getByLabelText("Zeitraum bis *"), "");
  expect(links()).toHaveLength(0);
  typeDate(screen.getByLabelText("Zeitraum bis *"), "31.12.2026");
  expect(links()).toHaveLength(ids.length);
  fireEvent.click(screen.getByRole("button", { name: "Anlegen" }));
  expect(post).toHaveBeenCalledWith("/api/economic-plans", expect.objectContaining(form));
});
