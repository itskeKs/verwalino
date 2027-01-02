import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { dateValue } from "../test/date";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type { EconomicPlan, HausgeldBookingRow } from "../api/types";
import { HausgeldBooking } from "./HausgeldBooking";

const plan = { id: "plan-1", property_id: "prop-1", plan_year: 2026, status: "finalized", superseded_by_id: null } as EconomicPlan;
const NAMES: Record<string, string> = {
  anna: "Anna Berg", karl: "Karl Weiß", lena: "Lena Roth", bernd: "Bernd Brandt", carla: "Carla Brandt",
};
const UNITS: Record<string, string> = { u1: "Einheit 1", u2: "Einheit 2", u3: "Einheit 3" };
const ownerLabel = (id: string) => NAMES[id] ?? id;
const owners = Object.keys(NAMES).map(id => ({ id }));
const unitLabel = (id: string) => UNITS[id] ?? id;

// The months `from` to `to` of one unit, owed by `debtors` (null: unknown), one row per unit and month.
function months(unit: string, debtors: string[] | null, from: number, to: number, amount: string, booked = false, draft = false): HausgeldBookingRow[] {
  return Array.from({ length: to - from + 1 }, (_, index) => ({
    unit_id: unit, debtor_ids: debtors, period_year: 2026, period_month: from + index, amount,
    value_date: `2026-${String(from + index).padStart(2, "0")}-01`, booked, draft,
  }));
}

// Unit 1 of Anna Berg all year; unit 2 of Karl Weiß until June and of Lena Roth from July, 400,00 € a month.
const offered = [...months("u1", ["anna"], 1, 12, "600.00"), ...months("u2", ["karl"], 1, 6, "400.00"), ...months("u2", ["lena"], 7, 12, "400.00")];
// The WEG of #1051: unit 2 of Bernd and Carla Brandt together (40,00 € a month), unit 3 of Bernd alone (20,00 € a month).
const brandt = [...months("u2", ["bernd", "carla"], 1, 12, "40.00"), ...months("u3", ["bernd"], 1, 12, "20.00")];
const accounts = [
  { id: "bank-1", property_id: "prop-1", account_type: "LAUFEND", label: "Hausgeldkonto", iban: "DE02120300000000202051", is_active: true },
  { id: "bank-old", property_id: "prop-1", account_type: "LAUFEND", label: "Altes Konto", iban: null, is_active: false },
];

function mocks(rows: HausgeldBookingRow[] = offered) {
  return vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/economic-plans/plan-1/hausgeld-booking") return rows as never;
    if (path === "/api/bank-accounts?property_id=prop-1") return accounts as never;
    throw new Error(`unexpected GET ${path}`);
  });
}

function show() {
  return render(<ConfirmProvider><MemoryRouter><HausgeldBooking plan={plan} owners={owners} ownerLabel={ownerLabel} unitLabel={unitLabel} /></MemoryRouter></ConfirmProvider>);
}

// Opens the form and chooses the unit and, where given, the payer.
async function openFor(unit: string, payer?: string) {
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  const select = await screen.findByLabelText("Einheit");
  chooseOption(select, unit);
  if (payer) chooseOption(screen.getByLabelText("Zahler"), payer);
}

const SELECT_ALL = "Alle offenen Monate auswählen";
const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
function selectAll() { fireEvent.click(screen.getByRole("button", { name: SELECT_ALL })); }
const dataRows = () => screen.getAllByRole("row").slice(1);

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("stays closed and loads nothing until the action is opened", () => {
  const get = mocks(); show();
  expect(screen.getByRole("button", { name: "Hausgeld buchen" })).toHaveAttribute("aria-expanded", "false");
  expect(get).not.toHaveBeenCalled();
});

it("offers the active accounts of the plan's property and the units with their open months", async () => {
  mocks(); show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  const account = await screen.findByLabelText("Bankkonto");
  expect(within(nativeSelect(account)).getAllByRole("option", { hidden: true }).map(o => o.textContent)).toEqual([
    "Bankkonto wählen", "Hausgeldkonto (DE02 1203 0000 0000 2020 51)"]);
  const units = within(nativeSelect(screen.getByLabelText("Einheit"))).getAllByRole("option", { hidden: true }).map(o => o.textContent);
  expect(units).toEqual(["Einheit wählen", "Einheit 1 – 12 offen", "Einheit 2 – 12 offen"]);
  expect(screen.queryByLabelText("Eigentümer")).not.toBeInTheDocument();
});

it("preselects the only unit and the only owner of a unit", async () => {
  mocks(months("u1", ["anna"], 1, 12, "600.00")); show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  await waitFor(() => expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 1 – 12 offen"));
  await waitFor(() => expect(nativeSelect(screen.getByLabelText("Zahler"))).toHaveDisplayValue("Anna Berg"));
  await waitFor(() => expect(dataRows()).toHaveLength(12));
});

it("gives the selection cell of a month no caption when the rows stack, and the checkbox keeps its name", async () => {
  mocks(); show(); await openFor("u1");
  for (const [index, row] of dataRows().entries()) {
    const box = within(row).getByRole("checkbox");
    // The `Auswahl` heading stays for screen readers; an empty label keeps it from being copied above the checkbox.
    expect(box.closest("td")).toHaveAttribute("data-label", "");
    expect(box.closest("td")).not.toHaveAttribute("data-header");
    expect(box).toHaveAccessibleName(`${MONTHS[index]} 2026 auswählen`);
  }
});

it("puts the toggle and the select-all button in groups of their own, so the buttons of the card fill the row together on a phone", async () => {
  mocks(); show(); await openFor("u1");
  expect(screen.getByRole("button", { name: "Hausgeld-Buchung schließen" }).parentElement).toHaveClass("actions");
  expect(screen.getByRole("button", { name: SELECT_ALL }).parentElement).toHaveClass("actions");
});

it("shows twelve months of a unit with its open amount and the due day as value date, none ticked", async () => {
  mocks(); show(); await openFor("u1");
  const rows = dataRows();
  expect(rows).toHaveLength(12);
  expect(within(rows[0]).getByText("Januar 2026")).toBeVisible();
  expect(within(rows[11]).getByText("Dezember 2026")).toBeVisible();
  for (const row of rows) {
    expect(within(row).getByRole("checkbox")).not.toBeChecked();
    expect(within(row).getByLabelText(/Betrag/)).toHaveValue("600,00");
  }
  expect(dateValue(within(rows[0]).getByLabelText(/Wertstellung/))).toBe("2026-01-01");
  expect(dateValue(within(rows[1]).getByLabelText(/Wertstellung/))).toBe("2026-02-01");
  expect(screen.getByRole("button", { name: "Ausgewählte Monate buchen" })).toBeDisabled();
});

it("lists the owners of a unit as payer and offers only the months the chosen payer owes", async () => {
  mocks(); show(); await openFor("u2");
  expect(within(nativeSelect(screen.getByLabelText("Zahler"))).getAllByRole("option", { hidden: true }).map(o => o.textContent)).toEqual([
    "Zahler wählen", "Karl Weiß", "Lena Roth"]);
  // Until a payer is chosen no month is shown and the page says why.
  expect(dataRows).toThrow();
  expect(screen.getByText("Wählen Sie den Zahler, um die Monate zu sehen, die er schuldet.")).toBeVisible();
  chooseOption(screen.getByLabelText("Zahler"), "lena");
  expect(dataRows().map(row => within(row).getByText(/ 2026$/).textContent)).toEqual([
    "Juli 2026", "August 2026", "September 2026", "Oktober 2026", "November 2026", "Dezember 2026"]);
  for (const row of dataRows()) expect(within(row).getByLabelText(/Betrag/)).toHaveValue("400,00");
  chooseOption(screen.getByLabelText("Zahler"), "karl");
  expect(dataRows()).toHaveLength(6);
  expect(within(dataRows()[0]).getByText("Januar 2026")).toBeVisible();
});

it("offers the payers in the order of the owners' names, not of their first names", async () => {
  mocks(brandt);
  const names: Record<string, string> = { bernd: "Bernd Zander", carla: "Carla Adler" };
  render(<ConfirmProvider><MemoryRouter><HausgeldBooking plan={plan} owners={[{ id: "carla" }, { id: "bernd" }]} ownerLabel={id => names[id]} unitLabel={unitLabel} /></MemoryRouter></ConfirmProvider>);
  await openFor("u2");
  expect(Array.from(nativeSelect(screen.getByLabelText("Zahler")).options).slice(1).map(option => option.text)).toEqual(["Carla Adler", "Bernd Zander"]);
});

it("offers a co-owned unit once a month with the full amount, paid by either co-owner", async () => {
  mocks(brandt); show(); await openFor("u2");
  expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 2 – 12 offen");
  expect(within(nativeSelect(screen.getByLabelText("Zahler"))).getAllByRole("option", { hidden: true }).map(o => o.textContent)).toEqual([
    "Zahler wählen", "Bernd Brandt", "Carla Brandt"]);
  chooseOption(screen.getByLabelText("Zahler"), "carla");
  expect(dataRows()).toHaveLength(12);
  for (const row of dataRows()) expect(within(row).getByLabelText(/Betrag/)).toHaveValue("40,00");
  chooseOption(screen.getByLabelText("Zahler"), "bernd");
  expect(dataRows()).toHaveLength(12);
  // The Stellplatz of Bernd alone has its own rows of 20,00 € and Bernd preselected.
  chooseOption(screen.getByLabelText("Einheit"), "u3");
  expect(nativeSelect(screen.getByLabelText("Zahler"))).toHaveDisplayValue("Bernd Brandt");
  expect(within(dataRows()[0]).getByLabelText(/Betrag/)).toHaveValue("20,00");
});

it("ticks only the open months of the chosen payer with one explicit control and clears them again", async () => {
  mocks([...months("u1", ["anna"], 1, 2, "600.00", true), ...months("u1", ["anna"], 3, 12, "600.00")]); show(); await openFor("u1");
  const ticked = () => dataRows().filter(row => (within(row).getByRole("checkbox") as HTMLInputElement).checked);
  expect(ticked()).toHaveLength(0);
  selectAll();
  expect(ticked()).toHaveLength(10);
  expect(within(dataRows()[0]).getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByText("10 Zahlungen · 6.000,00 €")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Auswahl aufheben" }));
  expect(ticked()).toHaveLength(0);
  fireEvent.click(within(dataRows()[4]).getByRole("checkbox"));
  expect(screen.getByText("1 Zahlung · 600,00 €")).toBeVisible();
});

it("starts unticked again after another payer or another unit is chosen", async () => {
  mocks(brandt); show(); await openFor("u2", "bernd"); selectAll();
  expect(screen.getByText("12 Zahlungen · 480,00 €")).toBeVisible();
  chooseOption(screen.getByLabelText("Zahler"), "carla");
  for (const row of dataRows()) expect(within(row).getByRole("checkbox")).not.toBeChecked();
  selectAll();
  chooseOption(screen.getByLabelText("Einheit"), "u3");
  for (const row of dataRows()) expect(within(row).getByRole("checkbox")).not.toBeChecked();
});

it("shows a booked month as booked and never submits it", async () => {
  mocks([...months("u1", ["anna"], 1, 2, "600.00", true), ...months("u1", ["anna"], 3, 12, "600.00")]);
  const post = vi.spyOn(api, "post").mockResolvedValue([]); show(); await openFor("u1");
  const rows = dataRows();
  expect(within(rows[0]).getByText("gebucht")).toBeVisible();
  expect(within(rows[0]).getByRole("checkbox")).toBeDisabled();
  expect(within(rows[0]).getByRole("checkbox")).not.toBeChecked();
  expect(within(rows[0]).queryByLabelText(/Betrag/)).not.toBeInTheDocument(); // the plan's values are not the booked ones
  expect(within(rows[2]).getByLabelText(/Betrag/)).toBeVisible();
  expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 1 – 10 offen");
  expect(post).not.toHaveBeenCalled();
});

it("gives the empty third cell of a booked month no caption when the rows stack below 900 px", async () => {
  mocks([...months("u1", ["anna"], 1, 1, "600.00", true), ...months("u1", ["anna"], 2, 2, "600.00", true, true), ...months("u1", ["anna"], 3, 3, "600.00")]);
  show(); await openFor("u1");
  const [booked, drafted, open] = dataRows().map(row => within(row).getAllByRole("cell")[2]);
  // Nothing is shown for a booked month (the plan's values are not the booked ones): the stacked row has no caption over nothing.
  expect(booked).toBeEmptyDOMElement();
  expect(booked).toHaveAttribute("data-label", "");
  expect(booked).not.toHaveAttribute("data-header");
  // A cell with content keeps the caption of its column.
  expect(drafted).toHaveTextContent("Entwurf unter „Zahlungen“ mit Monat buchen oder verwerfen");
  expect(drafted).toHaveAttribute("data-header", "Betrag (EUR) und Wertstellung");
  expect(open).toHaveAttribute("data-header", "Betrag (EUR) und Wertstellung");
});

it("offers a month with a smaller credit with its open amount", async () => {
  // Unit 2 of the Brandts owes 40,00 € for March, 20,00 € of it were paid by payments booked per owner before.
  mocks([...months("u2", ["bernd", "carla"], 1, 2, "40.00"), ...months("u2", ["bernd", "carla"], 3, 3, "20.00"), ...months("u2", ["bernd", "carla"], 4, 12, "40.00")]);
  show(); await openFor("u2", "carla");
  expect(within(dataRows()[2]).getByText("März 2026")).toBeVisible();
  expect(within(dataRows()[2]).getByLabelText(/Betrag/)).toHaveValue("20,00");
});

it("shows a month with a draft as a draft, offers no inputs for it and never submits it", async () => {
  mocks([...months("u1", ["anna"], 1, 1, "600.00"), ...months("u1", ["anna"], 2, 2, "600.00", false, true), ...months("u1", ["anna"], 3, 12, "600.00")]);
  const post = vi.spyOn(api, "post").mockResolvedValue([]); show(); await openFor("u1");
  expect(within(dataRows()[1]).getByText("Entwurf")).toBeVisible();
  expect(within(dataRows()[1]).queryByText("gebucht")).not.toBeInTheDocument();
  expect(within(dataRows()[1]).getByRole("checkbox")).toBeDisabled();
  expect(within(dataRows()[1]).queryByLabelText(/Betrag/)).not.toBeInTheDocument();
  // One sentence for a draft with and without a month: booking a draft without a month settles no month.
  expect(within(dataRows()[1]).getByText("Entwurf unter „Zahlungen“ mit Monat buchen oder verwerfen")).toBeVisible();
  expect(within(dataRows()[0]).queryByText("Entwurf")).not.toBeInTheDocument();
  expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 1 – 11 offen, 1 Entwurf");
  selectAll();
  expect(within(dataRows()[1]).getByRole("checkbox")).not.toBeChecked();
  expect(screen.getByText("11 Zahlungen · 6.600,00 €")).toBeVisible();
  expect(post).not.toHaveBeenCalled();
});

it("names a month that is both booked and a draft as booked and as a draft", async () => {
  mocks([...months("u1", ["anna"], 1, 1, "600.00", true, true), ...months("u1", ["anna"], 2, 12, "600.00")]); show(); await openFor("u1");
  const row = screen.getAllByRole("row")[1];
  expect(within(row).getByText("gebucht")).toBeVisible();
  expect(within(row).getByText("Entwurf")).toBeVisible();
  expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 1 – 11 offen, 1 Entwurf");
});

it("counts drafts in the unit list and keeps the booked-only wording for a unit without any", async () => {
  mocks([...months("u1", ["anna"], 1, 12, "600.00", true), ...months("u2", ["karl"], 1, 4, "400.00", true), ...months("u2", ["karl"], 5, 6, "400.00", false, true),
    ...months("u3", ["lena"], 7, 7, "400.00", false, true), ...months("u3", ["lena"], 8, 12, "400.00")]);
  show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  const units = within(nativeSelect(await screen.findByLabelText("Einheit"))).getAllByRole("option", { hidden: true }).map(o => o.textContent);
  expect(units).toEqual(["Einheit wählen", "Einheit 1 – alle gebucht", "Einheit 2 – 2 Entwürfe", "Einheit 3 – 5 offen, 1 Entwurf"]);
});

it("shows a month whose owner is unknown as such, cannot be ticked and is never submitted", async () => {
  // The ownership history has a gap on April's due date: the claim is 400,00 € and nobody can pay it.
  mocks([...months("u2", ["karl"], 1, 3, "400.00"), ...months("u2", null, 4, 4, "400.00"), ...months("u2", ["lena"], 5, 12, "400.00")]);
  const post = vi.spyOn(api, "post").mockResolvedValue([]); show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  expect(nativeSelect(await screen.findByLabelText("Einheit"))).toHaveDisplayValue("Einheit 2 – 11 offen, 1 Eigentümer unbekannt");
  await waitFor(() => expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveValue("u2"));
  // Before a payer is chosen only the month nobody owes shows; it is no month of any payer.
  await waitFor(() => expect(dataRows()).toHaveLength(1));
  expect(within(dataRows()[0]).getByText("April 2026")).toBeVisible();
  chooseOption(screen.getByLabelText("Zahler"), "karl");
  const rows = dataRows();
  expect(rows).toHaveLength(4);
  const april = rows[3];
  expect(within(april).getByText("April 2026")).toBeVisible();
  expect(within(april).getByText("Eigentümer unbekannt")).toBeVisible();
  expect(within(april).getByRole("checkbox")).toBeDisabled();
  expect(within(april).queryByLabelText(/Betrag/)).not.toBeInTheDocument();
  expect(within(april).queryByText(/0,00/)).not.toBeInTheDocument(); // not offered as 0,00
  selectAll();
  expect(screen.getByText("3 Zahlungen · 1.200,00 €")).toBeVisible();
  expect(post).not.toHaveBeenCalled();
});

it("books the ticked months in one confirmed request naming the unit and the payer", async () => {
  mocks();
  const created = months("u1", ["anna"], 1, 12, "600.00").map((row, index) => ({ ...row, id: `p${index}`, status: "booked" }));
  const post = vi.spyOn(api, "post").mockResolvedValue(created as never);
  show(); await openFor("u1");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  selectAll();
  fireEvent.change(within(dataRows()[0]).getByLabelText(/Wertstellung/), { target: { value: "2026-01-05" } });
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("12 Zahlungen über zusammen 7.200,00 € für Einheit 1, gezahlt von Anna Berg, buchen?");
  await confirmInApp("Buchen");
  expect(await screen.findByRole("status")).toHaveTextContent("12 Zahlungen über 7.200,00 € gebucht.");
  expect(post).toHaveBeenCalledTimes(1);
  const [path, body] = post.mock.calls[0] as [string, { bank_account_id: string; rows: Record<string, unknown>[] }];
  expect(path).toBe("/api/economic-plans/plan-1/hausgeld-booking");
  expect(body.bank_account_id).toBe("bank-1");
  expect(body.rows).toHaveLength(12);
  expect(body.rows[0]).toEqual({ unit_id: "u1", owner_profile_id: "anna", period_year: 2026, period_month: 1, amount: "600.00", value_date: "2026-01-05" });
  expect(body.rows[11]).toEqual({ unit_id: "u1", owner_profile_id: "anna", period_year: 2026, period_month: 12, amount: "600.00", value_date: "2026-12-01" });
  expect(screen.getByRole("link", { name: "Zahlungen ansehen" })).toHaveAttribute("href", "/zahlungen?bank_account_id=bank-1&payment_type=HAUSGELD_VORSCHUSS");
});

it("books January to March of a co-owned unit paid by one co-owner", async () => {
  mocks(brandt);
  const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u2", "carla");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  for (const index of [0, 1, 2]) fireEvent.click(within(dataRows()[index]).getByRole("checkbox"));
  expect(screen.getByText("3 Zahlungen · 120,00 €")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  expect(screen.getByRole("dialog")).toHaveTextContent("3 Zahlungen über zusammen 120,00 € für Einheit 2, gezahlt von Carla Brandt, buchen?");
  await confirmInApp("Buchen");

  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  const body = post.mock.calls[0][1] as { rows: Record<string, unknown>[] };
  expect(body.rows.map(r => [r.unit_id, r.owner_profile_id, r.period_month, r.amount])).toEqual([
    ["u2", "carla", 1, "40.00"], ["u2", "carla", 2, "40.00"], ["u2", "carla", 3, "40.00"]]);
});

it("sends only the ticked months and accepts a decimal comma amount", async () => {
  mocks();
  const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u2", "karl");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  const rows = dataRows();
  fireEvent.click(within(rows[0]).getByRole("checkbox"));
  fireEvent.click(within(rows[1]).getByRole("checkbox"));
  fireEvent.change(within(rows[1]).getByLabelText(/Betrag/), { target: { value: "390,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  const body = post.mock.calls[0][1] as { rows: { period_month: number; amount: string }[] };
  expect(body.rows.map(r => [r.period_month, r.amount])).toEqual([[1, "400.00"], [2, "390.50"]]);
});

it.each([["1.250,50", "1250.50"], ["1250,5", "1250.50"], ["1250.50", "1250.50"]])("reads the typed Hausgeld amount %s as %s", async (typed, sent) => {
  mocks();
  const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u2", "karl");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  const first = within(dataRows()[0]).getByLabelText(/Betrag/);
  fireEvent.click(within(dataRows()[0]).getByRole("checkbox"));
  fireEvent.change(first, { target: { value: typed } });
  expect(first).not.toHaveAttribute("aria-invalid", "true");
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
  expect((post.mock.calls[0][1] as { rows: { amount: string }[] }).rows[0].amount).toBe(sent);
});

it("opens a stored amount of a thousand or more with its thousands dot", async () => {
  mocks(months("u1", ["anna"], 1, 12, "1250.50")); show(); await openFor("u1");
  expect(within(dataRows()[0]).getByLabelText(/Betrag/)).toHaveValue("1.250,50");
});

it("refuses a thousands dot without the decimal comma instead of reading 1.250 as a decimal", async () => {
  mocks(); show(); await openFor("u2", "karl");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  const first = within(dataRows()[0]).getByLabelText(/Betrag/);
  fireEvent.click(within(dataRows()[0]).getByRole("checkbox"));
  fireEvent.change(first, { target: { value: "1.250" } });
  expect(first).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("button", { name: "Ausgewählte Monate buchen" })).toBeDisabled();
});

it("does not book when the confirmation is declined", async () => {
  mocks(); const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u1"); selectAll();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Abbrechen");
  expect(post).not.toHaveBeenCalled();
});

it("posts nothing as long as no month is ticked, even after choosing the account", async () => {
  mocks(); const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u1");
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  const book = screen.getByRole("button", { name: "Ausgewählte Monate buchen" });
  expect(book).toBeDisabled();
  fireEvent.click(book);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(post).not.toHaveBeenCalled();
  expect(screen.queryByText(/Zahlungen? · /)).not.toBeInTheDocument();
});

it("blocks booking without an account, without a payer, without a ticked month and with an invalid amount", async () => {
  mocks(brandt); const post = vi.spyOn(api, "post").mockResolvedValue([] as never);
  show(); await openFor("u2");
  // Two co-owners and none chosen: no month is shown, so none can be ticked.
  expect(screen.queryByRole("button", { name: SELECT_ALL })).not.toBeInTheDocument();
  chooseOption(screen.getByLabelText("Zahler"), "bernd");
  selectAll();
  const book = screen.getByRole("button", { name: "Ausgewählte Monate buchen" });
  expect(book).toBeDisabled();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  expect(book).toBeEnabled();
  const first = within(dataRows()[0]).getByLabelText(/Betrag/);
  for (const bad of ["0,00", "abc", "", "12,345"]) {
    fireEvent.change(first, { target: { value: bad } });
    expect(book).toBeDisabled();
    expect(first).toHaveAttribute("aria-invalid", "true");
  }
  expect(screen.getByText("Bitte geben Sie für jeden ausgewählten Monat einen Betrag über 0,00 € und ein Wertstellungsdatum an.")).toBeVisible();
  fireEvent.change(first, { target: { value: "40" } });
  expect(book).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: "Auswahl aufheben" }));
  expect(book).toBeDisabled();
  expect(post).not.toHaveBeenCalled();
});

it("reports a refusal other than a conflict and keeps the entries so the booking can be repeated", async () => {
  mocks();
  const post = vi.spyOn(api, "post")
    .mockRejectedValueOnce(new ApiError(422, "Das Bankkonto gehört nicht zum Objekt des Wirtschaftsplans."))
    .mockResolvedValueOnce([] as never);
  show(); await openFor("u1"); selectAll();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  fireEvent.change(within(screen.getAllByRole("row")[2]).getByLabelText(/Betrag/), { target: { value: "590,00" } });
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  expect(await screen.findByRole("alert")).toHaveTextContent("Das Bankkonto gehört nicht zum Objekt des Wirtschaftsplans.");
  expect(within(screen.getAllByRole("row")[2]).getByLabelText(/Betrag/)).toHaveValue("590,00");
  expect(within(screen.getAllByRole("row")[2]).getByRole("checkbox")).toBeChecked();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
});

it("shows the sentence of a payer who does not owe the month and keeps the entries", async () => {
  mocks(brandt);
  vi.spyOn(api, "post").mockRejectedValueOnce(new ApiError(422, "Carla Brandt schuldet das Hausgeld der Einheit 2 für März 2026 nicht."));
  show(); await openFor("u2", "carla"); selectAll();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  expect(await screen.findByRole("alert")).toHaveTextContent("Carla Brandt schuldet das Hausgeld der Einheit 2 für März 2026 nicht.");
  expect(within(dataRows()[2]).getByRole("checkbox")).toBeChecked();
});

it("reloads the offer after a conflict and shows the real state instead of the stale one", async () => {
  const get = mocks();
  const post = vi.spyOn(api, "post")
    .mockRejectedValueOnce(new ApiError(409, "Für Einheit 1 ist der Monat 03/2026 bereits gebucht."))
    .mockResolvedValueOnce([] as never);
  show(); await openFor("u1"); selectAll();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  const offerCalls = () => get.mock.calls.filter(([path]) => path === "/api/economic-plans/plan-1/hausgeld-booking").length;
  expect(offerCalls()).toBe(1);
  // Meanwhile March was booked elsewhere.
  get.mockImplementation(async path => {
    if (path === "/api/economic-plans/plan-1/hausgeld-booking") {
      return [...months("u1", ["anna"], 1, 2, "600.00"), ...months("u1", ["anna"], 3, 3, "600.00", true), ...months("u1", ["anna"], 4, 12, "600.00")] as never;
    }
    return accounts as never;
  });
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  expect(await screen.findByRole("alert")).toHaveTextContent("Für Einheit 1 ist der Monat 03/2026 bereits gebucht.");
  await waitFor(() => expect(offerCalls()).toBe(2));
  const rows = dataRows();
  expect(within(rows[2]).getByText("gebucht")).toBeVisible();
  expect(within(rows[2]).getByRole("checkbox")).toBeDisabled();
  expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue("Einheit 1 – 11 offen");
  // The reloaded state starts unticked; the user ticks again and the retry no longer names March.
  expect(screen.getByRole("button", { name: "Ausgewählte Monate buchen" })).toBeDisabled();
  selectAll();
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  await waitFor(() => expect(post).toHaveBeenCalledTimes(2));
  const body = post.mock.calls[1][1] as { rows: { period_month: number }[] };
  expect(body.rows.map(r => r.period_month)).toEqual([1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
});

it("reloads the offer after booking so the months show as booked", async () => {
  const get = mocks();
  const post = vi.spyOn(api, "post").mockResolvedValue(months("u1", ["anna"], 1, 12, "600.00") as never);
  show(); await openFor("u1"); selectAll();
  chooseOption(screen.getByLabelText("Bankkonto"), "bank-1");
  get.mockImplementation(async path => {
    if (path === "/api/economic-plans/plan-1/hausgeld-booking") return months("u1", ["anna"], 1, 12, "600.00", true) as never;
    return accounts as never;
  });
  fireEvent.click(screen.getByRole("button", { name: "Ausgewählte Monate buchen" }));
  await confirmInApp("Buchen");
  await screen.findByRole("status");
  expect(post).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(screen.getAllByText("gebucht")).toHaveLength(12));
  expect(screen.getByRole("button", { name: "Ausgewählte Monate buchen" })).toBeDisabled();
});

it("says so when the plan has nothing to book and when loading fails", async () => {
  mocks([]); const view = show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  expect(await screen.findByText("Der Plan enthält kein Hausgeld, das gebucht werden kann.")).toBeVisible();
  view.unmount();
  vi.spyOn(api, "get").mockRejectedValue(new ApiError(422, "Die Eigentumszeiträume oder Miteigentumsanteile für das Hausgeld sind unvollständig."));
  show();
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Die Eigentumszeiträume oder Miteigentumsanteile für das Hausgeld sind unvollständig.");
  mocks([]);
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText("Der Plan enthält kein Hausgeld, das gebucht werden kann.")).toBeVisible();
});

it("keeps twelve rows with long owner and unit names usable", async () => {
  const long = "Anna-Katharina Freifrau von Hohenzollern-Sigmaringen";
  const longUnit = "Einheit 12 – Dachgeschoss rechts mit Galerie und Dachterrasse";
  vi.spyOn(api, "get").mockImplementation(async path => (path.startsWith("/api/bank-accounts") ? accounts : months("u1", ["anna"], 1, 12, "1234.56")) as never);
  render(<ConfirmProvider><MemoryRouter><HausgeldBooking plan={plan} owners={owners} ownerLabel={() => long} unitLabel={() => longUnit} /></MemoryRouter></ConfirmProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  await waitFor(() => expect(nativeSelect(screen.getByLabelText("Einheit"))).toHaveDisplayValue(`${longUnit} – 12 offen`));
  await waitFor(() => expect(nativeSelect(screen.getByLabelText("Zahler"))).toHaveDisplayValue(long));
  await waitFor(() => expect(within(dataRows()[0]).getByLabelText(/Betrag/)).toHaveValue("1.234,56"));
});

it("handles many units: twenty units of twelve months are listed once each", async () => {
  const rows = Array.from({ length: 20 }, (_, index) => months(`unit-${index + 1}`, ["anna"], 1, 12, "50.00")).flat();
  mocks(rows);
  vi.spyOn(api, "post").mockResolvedValue([] as never);
  render(<ConfirmProvider><MemoryRouter><HausgeldBooking plan={plan} owners={owners} ownerLabel={ownerLabel} unitLabel={id => `Einheit ${id.replace("unit-", "")}`} /></MemoryRouter></ConfirmProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
  const units = within(nativeSelect(await screen.findByLabelText("Einheit"))).getAllByRole("option", { hidden: true }).map(o => o.textContent);
  expect(units).toHaveLength(21);
  expect(units.slice(1, 4)).toEqual(["Einheit 1 – 12 offen", "Einheit 2 – 12 offen", "Einheit 3 – 12 offen"]); // natural order, not 1, 10, 11
  chooseOption(screen.getByLabelText("Einheit"), "unit-20");
  expect(dataRows()).toHaveLength(12);
});

it("says in German that the server could not be reached", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  try {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Hausgeld buchen" }));
    expect(await screen.findByText(/Der Server ist nicht erreichbar\./)).toBeVisible();
    expect(screen.queryByText(/Failed to fetch/)).toBeNull();
  } finally {
    vi.unstubAllGlobals();
  }
});
