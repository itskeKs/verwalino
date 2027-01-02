import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { AuthCtx, type AuthContextValue } from "../auth/useAuth";
import { EconomicPlanDetailPage } from "./EconomicPlanDetailPage";
vi.mock("../components/FinancialCoverageReview", () => ({ FinancialCoverageReview: () => null }));
const costs = [{ category_id: "historical-id", category_code: "OLD", label: "Historische Heizung", planned_amount: "7100.10", distribution_key: "MEA", cost_group: "UMLAGEFAEHIG" }];
const draft = { id: "new", property_id: "p", status: "draft", plan_year: 2027, period_start: "2027-01-01", period_end: "2027-12-31", reserve_contribution_total: "6200.20", lines: [], draft_inputs: { planned_costs: costs, reserve_contribution_total: "6200.20" } };
const auth = { loading: false, session: { organization_id: "o", user_id: "u", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() } as AuthContextValue;
function show(role = "CLERK") {
  return render(<ConfirmProvider><AuthCtx.Provider value={{ ...auth, session: { ...auth.session!, role } as AuthContextValue["session"] }}><MemoryRouter initialEntries={["/wirtschaftsplaene/new"]}><Routes><Route path="/wirtschaftsplaene/:planId" element={<EconomicPlanDetailPage />} /></Routes></MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
}
function mocks(plan: object = draft) {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return plan as never;
    return [] as never;
  });
}
afterEach(() => { cleanup(); vi.restoreAllMocks(); });
it.each([1, 3, 28, 31, null])("shows resolved due day %s without changing historical values", async day => {
  mocks({ ...draft, monthly_due_day: day }); show();
  expect(await screen.findByText(`Fälligkeit: jeweils zum ${day ?? 1}. des Monats`)).toBeVisible();
});
it("names the rule that moves a due date below the plan's due day", async () => {
  mocks({ ...draft, monthly_due_day: 1 }); show();
  expect(await screen.findByText("Fälligkeit: jeweils zum 1. des Monats")).toBeVisible();
  expect(screen.getByText("Fällt der Termin auf einen Samstag, Sonntag oder Feiertag, gilt der nächste Werktag. "
    + "Liegt er vor dem Beginn des Plans, gilt der erste Werktag des Plans; liegt er nach dem Ende des Plans, gilt der letzte Tag des Plans.")).toBeVisible();
});
it("rehydrates uncomputed stored rows and reserve on reload and computes exact category IDs/strings", async () => {
  mocks(); const post = vi.spyOn(api, "post").mockResolvedValue(draft);
  let view = show(); await screen.findByDisplayValue("7.100,10");
  const category = screen.getByRole("combobox", { name: "Kategorie 1" });
  expect(screen.getByText("Miteigentumsanteile")).toBeVisible();
  expect(category).not.toHaveTextContent(/OLD|historical-id/);
  expect(category).toHaveTextContent(/Historische Heizung \(historische Kategorie\)/);
  fireEvent.keyDown(category, { key: "Enter" });
  expect(screen.getByRole("option", { name: /Historische Heizung \(historische Kategorie\)/ })).toHaveAttribute("aria-disabled", "true");
  fireEvent.keyDown(category, { key: "Escape" });
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("6.200,20");
  view.unmount(); view = show(); await screen.findByDisplayValue("7.100,10");
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await screen.findByRole("button", { name: "Berechnen" });
  expect(post).toHaveBeenCalledWith("/api/economic-plans/new/compute", { planned_costs: costs, reserve_contribution_total: "6200.20" });
  view.unmount();
});
it("does not overwrite edits with action response draft_inputs", async () => {
  mocks(); vi.spyOn(api, "post").mockResolvedValue(draft); show();
  const amount = await screen.findByDisplayValue("7.100,10"); fireEvent.change(amount, { target: { value: "7200.99" } });
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "6300.99" } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" })); await screen.findByRole("button", { name: "Berechnen" });
  expect(screen.getByDisplayValue("7200.99")).toBeInTheDocument(); expect(screen.getByDisplayValue("6300.99")).toBeInTheDocument();
});
it("keeps the stored reserve and leaves cost rows empty in a new manual draft", async () => {
  mocks({ ...draft, draft_inputs: null }); show();
  await screen.findByText("Geplante Kosten");
  expect(screen.queryByLabelText("Kategorie 1")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("6.200,20");
});
async function showManualDraft() {
  const manual = { ...draft, reserve_contribution_total: "0.00", draft_inputs: null };
  mocks(manual);
  const post = vi.spyOn(api, "post").mockResolvedValue({
    ...manual, lines: [{ id: "advance", owner_profile_id: "owner", planned_amount: "7200.00", monthly_amount: "600.00" }],
    draft_inputs: { reserve_contribution_total: "0", planned_costs: [{
      category_code: "", label: "", planned_amount: "7200", distribution_key: "MEA", cost_group: "UMLAGEFAEHIG", category_id: null,
    }] },
  });
  show();
  expect(await screen.findByRole("cell", { name: "0,00 €" })).toBeVisible();
  expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("0,00");
  fireEvent.click(screen.getByRole("button", { name: "+ Position" }));
  return post;
}
it("puts the lone button of the cost editor in an actions row, so it fills the row on a phone like its neighbours", async () => {
  await showManualDraft();
  expect(screen.getByRole("button", { name: "+ Position" }).parentElement).toHaveClass("actions");
});
it.each([[" 7200.00 ", "7200.00"], ["7200,00", "7200.00"], ["7.200,00", "7200.00"], ["7200", "7200.00"]])("computes a new zero-reserve draft with typed cost %j as %s", async (enteredAmount, sent) => {
  const post = await showManualDraft();
  fireEvent.change(screen.getByLabelText("Position – Jahresbetrag"), { target: { value: enteredAmount } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByRole("cell", { name: "600,00 €" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Finalisieren" })).toBeEnabled();
  expect(post).toHaveBeenCalledWith("/api/economic-plans/new/compute", expect.objectContaining({
    reserve_contribution_total: "0.00",
    planned_costs: [expect.objectContaining({ planned_amount: sent })],
  }));
});
it.each(["7200.000", "7200.", "7.200", "12000,0x", ""])("keeps the typed cost %j, names its field in German and sends nothing", async enteredAmount => {
  const post = await showManualDraft();
  const field = screen.getByLabelText("Position – Jahresbetrag");
  fireEvent.change(field, { target: { value: enteredAmount } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Position – Jahresbetrag: Bitte eine Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.");
  expect(alert).not.toHaveTextContent(/planned_amount|kein gültiger Betrag/);
  expect(field).toHaveValue(enteredAmount);
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(post).not.toHaveBeenCalled();
});
it("computes the plan of the user check with German amounts and sends decimals", async () => {
  const post = await showManualDraft();
  fireEvent.click(screen.getByRole("button", { name: "+ Position" }));
  const [garden, administration] = screen.getAllByLabelText("Position – Jahresbetrag");
  fireEvent.change(garden, { target: { value: "4.000,00" } });
  fireEvent.change(administration, { target: { value: "3.000,00" } });
  fireEvent.change(screen.getByLabelText("Rücklagenzuführung (Jahr)"), { target: { value: "6.000,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  await screen.findByRole("cell", { name: "600,00 €" });
  expect(post.mock.calls[0][1]).toMatchObject({
    reserve_contribution_total: "6000.00",
    planned_costs: [expect.objectContaining({ planned_amount: "4000.00" }), expect.objectContaining({ planned_amount: "3000.00" })],
  });
});
it.each([
  ["Berechnen", ""], ["Berechnen", "kein Betrag"], ["Berechnen", "-1"], ["Finalisieren", ""],
])("rejects %s with reserve '%s' and preserves edited costs", async (button, invalid) => {
  mocks();
  const post = vi.spyOn(api, "post").mockResolvedValue(draft);
  show();
  const amount = await screen.findByDisplayValue("7.100,10");
  fireEvent.change(amount, { target: { value: "7200.00" } });
  const reserve = screen.getByLabelText("Rücklagenzuführung (Jahr)");
  fireEvent.change(reserve, { target: { value: invalid } });
  fireEvent.click(screen.getByRole("button", { name: button }));
  const message = "Rücklagenzuführung (Jahr): Bitte eine nichtnegative Zahl wie 1.234,56 mit höchstens zwei Nachkommastellen eingeben.";
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(reserve).toHaveAttribute("aria-invalid", "true");
  expect(reserve).toHaveAccessibleDescription(message);
  expect(amount).toHaveValue("7200.00");
  expect(post).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.change(reserve, { target: { value: "0,00" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: button }));
  if (button === "Finalisieren") await confirmInApp("Finalisieren");
  await screen.findByRole("button", { name: "Berechnen" });
  expect(post).toHaveBeenCalledWith(
    `/api/economic-plans/new/${button === "Berechnen" ? "compute" : "finalize"}`,
    { planned_costs: [{ ...costs[0], planned_amount: "7200.00" }], reserve_contribution_total: "0.00" },
  );
});
it("hydrates the next plan on route changes without leaking active edits", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return draft as never;
    if (path === "/api/economic-plans/next") return { ...draft, id: "next", plan_year: 2028, draft_inputs: { planned_costs: [{ ...costs[0], planned_amount: "8100.01" }], reserve_contribution_total: "6400.10" } } as never;
    return [] as never;
  });
  render(<ConfirmProvider><AuthCtx.Provider value={auth}><MemoryRouter initialEntries={["/wirtschaftsplaene/new"]}><Link to="/wirtschaftsplaene/next">Nächster Plan</Link><Routes><Route path="/wirtschaftsplaene/:planId" element={<EconomicPlanDetailPage />} /></Routes></MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
  const amount = await screen.findByDisplayValue("7.100,10");
  expect(screen.queryByText(/historical-id|Kategorie-ID/)).not.toBeInTheDocument();
  fireEvent.change(amount, { target: { value: "7777.77" } }); fireEvent.click(screen.getByRole("link", { name: "Nächster Plan" }));
  await screen.findByDisplayValue("8.100,01"); expect(screen.getByLabelText("Rücklagenzuführung (Jahr)")).toHaveValue("6.400,10");
  expect(screen.queryByDisplayValue("7777.77")).not.toBeInTheDocument();
});
it("does not expose draft write controls to read-only sessions", async () => {
  mocks(); show("READ_ONLY"); await screen.findByRole("heading", { name: /Wirtschaftsplan 2027/ });
  expect(screen.queryByRole("button", { name: "Berechnen" })).not.toBeInTheDocument(); expect(screen.queryByRole("button", { name: "Finalisieren" })).not.toBeInTheDocument();
});

const advanceLines = [
  { id: "line-02", owner_profile_id: "owner", unit_id: "unit-02", planned_amount: "900.00", monthly_amount: "75.00", distribution_base_share: "750", distribution_base_total: "1000" },
  { id: "line-01", owner_profile_id: "owner", unit_id: "unit-01", planned_amount: "300.00", monthly_amount: "25.00", distribution_base_share: "250", distribution_base_total: "1000" },
];
function advanceMocks(status: string, units: object[] | Error) {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return {
      ...draft, status, lines: advanceLines, monthly_due_day: 28,
      addressees: status === "finalized" ? [{ unit_id: "unit-01", unit_number: "01",
        owner_profile_id: "historical-owner", owner_name: "Historischer Empfänger", key_date: "2027-01-01" }] : [],
    } as never;
    if (path === "/api/units?property_id=p") {
      if (units instanceof Error) throw units;
      return units as never;
    }
    if (path === "/api/owner-profiles") return [{ id: "owner", person_id: "person" }] as never;
    if (path === "/api/persons") return [{ id: "person", first_name: "Friedrich-Wilhelm", last_name: "Muster-Beispielhausen" }] as never;
    return [] as never;
  });
}
it("keeps the existing plan when the correction dialog is cancelled", async () => {
  advanceMocks("finalized", []);
  const post = vi.spyOn(api, "post");
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Korrektur erstellen" }));
  expect(screen.getByRole("dialog")).toHaveAccessibleName("Korrektur-Wirtschaftsplan anlegen?");
  expect(screen.getByRole("dialog")).toHaveAccessibleDescription("Der bestehende Plan bleibt erhalten.");
  await confirmInApp("Abbrechen");
  expect(post).not.toHaveBeenCalled();
});

it.each(["draft", "finalized"])("associates each unit with its own stored advance amounts in the %s view", async status => {
  advanceMocks(status, [
    { id: "unit-01", number: "01", location: "Vorderhaus" },
    { id: "unit-02", number: "02", location: "Hinterhaus" },
  ]);
  show();
  expect(await screen.findByText("Fälligkeit: jeweils zum 28. des Monats")).toBeVisible();
  if (status === "finalized") {
    expect(screen.getByRole("region", { name: "Dokumentempfänger" })).toHaveTextContent("Einheit 01: Historischer Empfänger");
  }
  for (const [label, annual, monthly] of [["01 – Vorderhaus", "300,00 €", "25,00 €"], ["02 – Hinterhaus", "900,00 €", "75,00 €"]]) {
    const labelCell = await screen.findByText(`Einheit ${label}`, { exact: true });
    // `break-words` would keep a unit number without a space as the column's minimum width and widen the table past its card.
    expect(labelCell).not.toHaveClass("break-words");
    const row = within(labelCell.closest("tr")!);
    expect(row.getByText("Friedrich-Wilhelm Muster-Beispielhausen")).toBeInTheDocument();
    expect(row.getByText(annual, { exact: true })).toBeInTheDocument();
    expect(row.getByText(monthly, { exact: true })).toBeInTheDocument();
  }
});
it.each(["draft", "finalized"])("shows an uneven annual advance as its installment split and an even one as one amount in the %s view", async status => {
  // 1.000,00 is 4 x 83,34 + 8 x 83,33; 1.200,00 is twelve times 100,00.
  const lines = [
    { id: "uneven", owner_profile_id: "owner", unit_id: "unit-01", planned_amount: "1000.00", monthly_amount: "83.34" },
    { id: "even", owner_profile_id: "owner", unit_id: "unit-02", planned_amount: "1200.00", monthly_amount: "100.00" },
  ];
  mocks({ ...draft, status, plan_year: 2026, period_start: "2026-01-01", period_end: "2026-12-31", lines });
  show();
  const uneven = within((await screen.findByText("1.000,00 €", { exact: true })).closest("tr")!);
  expect(uneven.getByText("83,34 €", { exact: true })).toHaveTextContent("83,34 € (Januar–April)");
  expect(uneven.getByText("83,33 €", { exact: true })).toHaveTextContent("83,33 € (Mai–Dezember)");
  const even = within(screen.getByText("1.200,00 €", { exact: true }).closest("tr")!);
  expect(even.getByText("100,00 €", { exact: true })).toHaveTextContent(/^100,00 €$/);
});
it("counts the installment months from the plan's first month", async () => {
  const line = { id: "uneven", owner_profile_id: "owner", unit_id: "unit-01", planned_amount: "1000.00", monthly_amount: "83.34" };
  mocks({ ...draft, status: "finalized", plan_year: 2026, period_start: "2026-07-01", period_end: "2027-06-30", lines: [line] });
  show();
  const row = within((await screen.findByText("1.000,00 €", { exact: true })).closest("tr")!);
  expect(row.getByText("83,34 €", { exact: true })).toHaveTextContent("83,34 € (Juli–Oktober)");
  expect(row.getByText("83,33 €", { exact: true })).toHaveTextContent("83,33 € (November–Juni)");
});
it.each([
  ["a plan shorter than twelve months", "2026-07-01", "2026-09-30", "Vorschuss im Zeitraum"],
  ["a plan of twelve calendar months touched but not a year", "2026-03-15", "2027-02-28", "Vorschuss im Zeitraum"],
  ["a calendar year", "2026-01-01", "2026-12-31", "Jahresvorschuss"],
  ["a year starting mid-year", "2026-07-01", "2027-06-30", "Jahresvorschuss"],
  ["a year starting mid-month", "2026-07-15", "2027-07-14", "Jahresvorschuss"],
])("labels the owner advance of %s (%s to %s) %s", async (_case, start, end, label) => {
  const line = { id: "advance", owner_profile_id: "owner", unit_id: "unit-01", planned_amount: "3000.00", monthly_amount: "1000.00" };
  mocks({ ...draft, status: "finalized", plan_year: Number(start.slice(0, 4)), period_start: start, period_end: end, lines: [line] });
  show();
  const row = (await screen.findByText("3.000,00 €", { exact: true })).closest("table")!;
  const headers = within(row).getAllByRole("columnheader").map(header => header.textContent);
  expect(headers).toEqual(["Eigentümer / Einheit", "Anteilsbasis", label, "monatlich"]);
});
it.each([
  ["absent lookup data", []],
  ["empty current number", [{ id: "unit-01", number: "", location: "" }]],
  ["lookup failure", new Error("Synthetic lookup failure")],
])("keeps stored amounts visible with an explicit unit-label fallback for %s", async (_reason, units) => {
  advanceMocks("finalized", units as object[] | Error); show();
  const fallbacks = await screen.findAllByText("Einheit (Bezeichnung nicht verfügbar)", { exact: true });
  expect(fallbacks.some(fallback => within(fallback.closest("tr")!).queryByText("300,00 €", { exact: true }))).toBe(true);
});
it("distinguishes an absent unit reference from an unavailable current label", async () => {
  mocks({ ...draft, lines: [{ ...advanceLines[0], unit_id: null }] }); show();
  const fallback = await screen.findByText("Einheit nicht zugeordnet", { exact: true });
  expect(within(fallback.closest("tr")!).getByText("900,00 €", { exact: true })).toBeInTheDocument();
});

it("shows the frozen plan addressee and the plan-start date", async () => {
  mocks({ ...draft, status: 'finalized', addressees: [{ unit_id: 'unit-2', unit_number: '2',
    owner_profile_id: 'karl', owner_name: 'Karl Weiß', key_date: '2026-01-01' }] });
  show();
  const recipients = await screen.findByRole('region', { name: 'Dokumentempfänger' });
  expect(recipients).toHaveTextContent('Einheit 2: Karl Weiß');
  expect(recipients).toHaveTextContent('Eigentümer am 01.01.2026');
});
it.each([
  [new ApiError(404, "Wirtschaftsplan nicht gefunden."), "Wirtschaftsplan nicht gefunden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert."],
  [new Error("Synthetic network failure"), "Synthetic network failure"],
])("renders load errors without the API class prefix and preserves auth and fallback: %s", async (error, expected) => {
  const get = vi.spyOn(api, "get").mockRejectedValue(error);
  try {
    show();
    const rendered = await screen.findByText(expected, { exact: true });
    expect(rendered.firstChild?.textContent?.trim()).toBe(expected);
    expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  } finally { get.mockRestore(); }
});

it("requires updated results before finalizing edits to a calculated draft", async () => {
  const advance = { id: "advance", owner_profile_id: "owner", planned_amount: "7200.00", monthly_amount: "600.00" };
  const savedCosts = [{ ...costs[0], planned_amount: "7200" }];
  const computed = { ...draft, lines: [advance], draft_inputs: { ...draft.draft_inputs, planned_costs: savedCosts } };
  mocks(computed);
  vi.spyOn(api, "post").mockResolvedValue({
    ...computed,
    lines: [{ ...advance, planned_amount: "8400.00", monthly_amount: "700.00" }],
    draft_inputs: { ...computed.draft_inputs, planned_costs: [{ ...savedCosts[0], planned_amount: "8400" }] },
  });
  show();
  expect(await screen.findByRole("cell", { name: "600,00 €" })).toBeVisible();
  const finalize = screen.getByRole("button", { name: "Finalisieren" });
  const amount = screen.getByRole("textbox", { name: "Historische Heizung – Jahresbetrag" });
  fireEvent.change(amount, { target: { value: "7200.00" } });
  expect(finalize).toBeEnabled();

  fireEvent.change(amount, { target: { value: "7200.001" } });
  expect(finalize).toBeDisabled();

  fireEvent.change(amount, { target: { value: "8400.00" } });
  expect(screen.queryByRole("cell", { name: "600,00 €" })).not.toBeInTheDocument();
  expect(finalize).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  expect(await screen.findByRole("cell", { name: "700,00 €" })).toBeVisible();
  expect(finalize).toBeEnabled();
});

it("keeps an edit made during computation dirty when the result arrives", async () => {
  const computed = {
    ...draft,
    lines: [{ id: "advance", owner_profile_id: "owner", planned_amount: "7200.00", monthly_amount: "600.00" }],
    draft_inputs: { ...draft.draft_inputs, planned_costs: [{ ...costs[0], planned_amount: "7200" }] },
  };
  let finish!: (response: typeof computed) => void;
  mocks();
  vi.spyOn(api, "post").mockReturnValue(new Promise<typeof computed>(resolve => { finish = resolve; }));
  show();
  const amount = await screen.findByDisplayValue("7.100,10");
  fireEvent.change(amount, { target: { value: "7200,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Berechnen" }));
  fireEvent.change(amount, { target: { value: "8400.00" } });
  await act(async () => finish(computed));

  const finalize = screen.getByRole("button", { name: "Finalisieren" });
  expect(amount).toHaveValue("8400.00");
  expect(screen.queryByRole("cell", { name: "600,00 €" })).not.toBeInTheDocument();
  expect(finalize).toBeDisabled();

  fireEvent.change(amount, { target: { value: "7200,00" } });
  expect(screen.getByRole("cell", { name: "600,00 €" })).toBeVisible();
  expect(finalize).toBeEnabled();
});

it.each([
  ["a finalized plan for a writer", { status: "finalized" }, "CLERK", true],
  ["a draft plan", { status: "draft" }, "CLERK", false],
  ["a superseded plan", { status: "finalized", superseded_by_id: "next" }, "CLERK", false],
  ["a read-only session", { status: "finalized" }, "READ_ONLY", false],
])("offers the Hausgeld booking only on the current finalized plan for writers: %s", async (_case, change, role, offered) => {
  mocks({ ...draft, ...change, lines: [advanceLines[0]] }); show(role);
  await screen.findByRole("heading", { name: /Wirtschaftsplan 2027/ });
  expect(!!screen.queryByRole("button", { name: "Hausgeld buchen" })).toBe(offered);
});

it.each(["Berechnen", "Finalisieren"])("shows the co-owner share refusal of %s with the unit, the sum and the action", async button => {
  const message = "Die Miteigentumsanteile der Eigentümer von Einheit 1 ergeben zum Planbeginn am 01.01.2027 zusammen 80 statt 1 oder 100. Bitte korrigieren Sie die MEA-Anteile mit „Korrigieren“ in der Eigentümer-Historie der Einheit und berechnen Sie den Wirtschaftsplan erneut.";
  const advance = { id: "advance", owner_profile_id: "owner", planned_amount: "7200.00", monthly_amount: "600.00" };
  const scroll = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scroll });
  // The refusal discards the earlier result on the server, so the page loaded afterwards has no lines.
  let refused = false;
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return { ...draft, lines: refused ? [] : [advance] } as never;
    return [] as never;
  });
  vi.spyOn(api, "post").mockImplementation(async () => { refused = true; throw new ApiError(422, message, "weg_co_owner_shares_mismatch"); });
  try {
    show();
    expect(await screen.findByRole("cell", { name: "600,00 €" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: button }));
    if (button === "Finalisieren") await confirmInApp("Finalisieren");
    const banner = await screen.findByText(/Fehler:/);
    expect(banner.parentElement).toHaveTextContent(message);
    expect(screen.getByDisplayValue("7.100,10")).toBeInTheDocument();
    // No amount of the earlier calculation stays under the refusal.
    await waitFor(() => expect(screen.queryByRole("cell", { name: "600,00 €" })).not.toBeInTheDocument());
    expect(screen.queryByRole("heading", { name: "Hausgeld-Vorschüsse je Eigentümer" })).not.toBeInTheDocument();
    // The message is brought into view: it sits above the table, out of view of the button.
    expect(scroll).toHaveBeenCalled();
    expect(scroll.mock.contexts[0]).toBe(banner.closest(".weg-action-error"));
  } finally { Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView"); }
});

const periodRefusal = "Für diesen Zeitraum ist bereits der Wirtschaftsplan 2027 dieses Objekts finalisiert. Änderungen sind nur über eine Korrektur dieses Plans möglich.";
it("links the plan named by the period refusal and opens it without the refusal", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return draft as never;
    if (path === "/api/economic-plans/old") return { ...draft, id: "old", status: "finalized", draft_inputs: null } as never;
    return [] as never;
  });
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, periodRefusal, "plan_period_conflict", undefined,
    { code: "plan_period_conflict", message: periodRefusal, existing_plan_id: "old", existing_plan_name: "Wirtschaftsplan 2027" }));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Finalisieren" }));
  await confirmInApp("Finalisieren");
  const refusal = await screen.findByRole("alert");
  expect(refusal).toHaveTextContent(`Fehler: ${periodRefusal}`);
  const link = within(refusal).getByRole("link", { name: "Wirtschaftsplan 2027" });
  expect(link).toHaveAttribute("href", "/wirtschaftsplaene/old");
  fireEvent.click(link);
  expect(await screen.findByRole("heading", { name: "Wirtschaftsplan 2027 Finalisiert" })).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
it("shows a period refusal that carries no plan as the sentence alone", async () => {
  const message = "Der Zeitraum überschneidet einen finalisierten Wirtschaftsplan dieses Objekts.";
  mocks();
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, message, "plan_period_conflict", undefined,
    { code: "plan_period_conflict", message }));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Finalisieren" }));
  await confirmInApp("Finalisieren");
  const refusal = await screen.findByRole("alert");
  expect(refusal).toHaveTextContent(`Fehler: ${message}`);
  expect(within(refusal).queryByRole("link")).not.toBeInTheDocument();
});

it("keeps the stored result visible when the failed request left it on the server", async () => {
  const advance = { id: "advance", owner_profile_id: "owner", planned_amount: "7200.00", monthly_amount: "600.00" };
  mocks({ ...draft, lines: [advance] });
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(503, "Berechnung vorübergehend nicht verfügbar."));
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Berechnen" }));
  expect(await screen.findByText(/Fehler:/)).toBeVisible();
  expect(screen.getByRole("cell", { name: "600,00 €" })).toBeVisible();
});

it("keeps the title and the way back around a lost read and names the unreachable server", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
    expect(screen.getByRole("heading", { level: 1, name: "Wirtschaftsplan" })).toBeVisible();
    expect(screen.getByRole("link", { name: "← Alle Wirtschaftspläne" })).toHaveAttribute("href", "/wirtschaftsplaene");
    expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
  } finally {
    vi.unstubAllGlobals();
  }
});

it("asks for the category without dashes, breaks long names and names an unknown status in German", async () => {
  const long = "P".repeat(60);
  const line = { id: "advance", owner_profile_id: "op", unit_id: "unit", planned_amount: "12.00", monthly_amount: "1.00" };
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/new") return { ...draft, draft_inputs: null, lines: [line], status: "archived" } as never;
    if (path === "/api/properties") return [{ id: "p", name: long }] as never;
    if (path === "/api/owner-profiles") return [{ id: "op", person_id: "person" }] as never;
    if (path === "/api/persons") return [{ id: "person", first_name: "Ada", last_name: long }] as never;
    if (path.startsWith("/api/units")) return [{ id: "unit", number: long }] as never;
    return [] as never;
  });
  const view = show();
  await screen.findByRole("heading", { name: "Hausgeld-Vorschüsse je Eigentümer" });
  expect(Array.from(view.container.querySelectorAll(".breakable-token"), token => token.textContent)).toEqual([long, long, long]);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Unbekannter Status");
  view.unmount();
  mocks({ ...draft, draft_inputs: null });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "+ Position" }));
  expect(nativeSelect(screen.getByRole("combobox", { name: "Kategorie 1" })).options[0].text).toBe("Kategorie wählen");
});
