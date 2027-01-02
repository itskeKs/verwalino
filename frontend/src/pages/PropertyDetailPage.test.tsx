import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { AuthCtx } from "../auth/useAuth";
import { PropertyDetailPage } from "./PropertyDetailPage";
import * as endpoints from "../api/endpoints";
import { ApiError } from "../api/client";
import type { ManagementType, MeaScaleStatus, PropertyKnowledgeOverview, Unit } from "../api/types";
import { withRefusalView } from "../test/refusalView";

withRefusalView();

vi.mock("../components/AttachmentsPanel", () => ({
  AttachmentsPanel: ({ propertyId, unitId, personId, canWrite }: { propertyId?: string; unitId?: string; personId?: string; canWrite: boolean }) =>
    <section aria-label="Dokumente" data-property={propertyId} data-unit={unitId} data-person={personId} data-can-write={String(canWrite)} />,
}));

vi.mock("../components/MeterPanel", () => ({
  MeterPanel: ({ propertyId, unitId, canWrite }: { propertyId: string; unitId?: string; canWrite: boolean }) =>
    <section aria-label="Zähler" data-property={propertyId} data-unit={unitId} data-can-write={String(canWrite)} />,
}));
vi.mock("../components/WegDunningFees", () => ({
  WegDunningFees: ({ propertyId, canEdit }: { propertyId: string; canEdit: boolean }) =>
    <section aria-label="Mahngebühren für Eigentümer" data-property={propertyId} data-can-edit={String(canEdit)} />,
}));
vi.mock("../api/endpoints", async (importOriginal) => ({
  ...await importOriginal<typeof endpoints>(),
  getProperty: vi.fn(), listUnits: vi.fn(), getPropertyKnowledge: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(endpoints.getProperty).mockResolvedValue({
    id: "property", name: "T30 Haus", management_type: "MIET", fiscal_year_start_month: 1,
    mea_scale_status: "CONFIRMED", mea_denominator: 1000,
  } as never);
  vi.mocked(endpoints.listUnits).mockResolvedValue([]);
  vi.mocked(endpoints.getPropertyKnowledge).mockResolvedValue(null as never);
});

function renderMeaProperty(managementType: ManagementType, mea: (string | null)[], status: MeaScaleStatus = "LEGACY_UNCONFIRMED", role = "CLERK") {
  vi.mocked(endpoints.getProperty).mockResolvedValue({
    id: "property", name: "Musterhaus", management_type: managementType,
    fiscal_year_start_month: 1, mea_scale_status: status,
    mea_denominator: status === "CONFIRMED" ? 1000 : null,
  } as never);
  vi.mocked(endpoints.listUnits).mockResolvedValue(mea.map((share, index): Unit => ({
    id: `unit-${index}`, property_id: "property", number: String(index + 1),
    location: "Gartenflügel", usage_type: "WOHNUNG", area: null, heated_area: null,
    mea: share, building_part: "",
  })));
  return render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
}

it.each([
  [new ApiError(404, "Objekt nicht gefunden."), "Objekt nicht gefunden."],
  [new ApiError(404, "Synthetic missing record"), "Objekt nicht gefunden."],
  [new ApiError(401, "Unauthorized"), "Nicht authentifiziert."],
  [new Error("Synthetic network failure"), "Synthetic network failure"],
])("renders missing-property load errors in German and preserves auth and fallback: %s", async (error, expected) => {
  vi.mocked(endpoints.getProperty).mockRejectedValue(error);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/missing"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
  expect(await screen.findByText(expected, { exact: true })).toHaveTextContent(expected);
  expect(screen.queryByText(/ApiError:/)).not.toBeInTheDocument();
  expect(endpoints.getProperty).toHaveBeenCalledWith("missing");
  expect(screen.queryByRole("heading", { name: "T30 Haus" })).not.toBeInTheDocument();
});

it.each([{ shares: [] }, { shares: [null, null] }])("hides MEA confirmation and the unit field for MIET without recorded shares ($shares)", async ({ shares }) => {
  renderMeaProperty("MIET", shares);
  await screen.findByRole("heading", { name: "Musterhaus" });
  expect(screen.queryByRole("heading", { name: "MEA-Skala bestätigen" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Einheit" }));
  expect(screen.queryByLabelText("MEA (Miteigentumsanteil)")).not.toBeInTheDocument();
});

it.each<ManagementType>(["WEG", "MISCH", "SEV"])("shows German MEA confirmation and the unit field for %s without shares", async managementType => {
  renderMeaProperty(managementType, [null]);
  expect(await screen.findByRole("heading", { name: "MEA-Skala bestätigen" })).toBeVisible();
  expect(screen.getByText("Skala noch nicht bestätigt")).toBeVisible();
  expect(screen.queryByText("LEGACY_UNCONFIRMED")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Einheit" }));
  expect(screen.getByLabelText("MEA (Miteigentumsanteil)")).toBeVisible();
});

it.each([["250.000000", "250"], ["0.000000", "0"]])("keeps MEA confirmation and existing MIET share %s editable as %s", async (share, whole) => {
  renderMeaProperty("MIET", [null, share]);
  expect(await screen.findByRole("heading", { name: "MEA-Skala bestätigen" })).toBeVisible();
  expect(screen.getByText(`${whole} (Zähler/Skala unbestätigt)`)).toBeVisible();
  fireEvent.click(screen.getAllByRole("button", { name: "Bearbeiten" })[1]);
  expect(screen.getByLabelText("MEA (Miteigentumsanteil)")).toHaveValue(whole); // the form takes a whole number (#1058)
});

it("keeps confirmed MIET shares editable without asking to confirm again", async () => {
  renderMeaProperty("MIET", ["250.000000"], "CONFIRMED");
  await screen.findByRole("heading", { name: "Musterhaus" });
  expect(screen.queryByRole("heading", { name: "MEA-Skala bestätigen" })).not.toBeInTheDocument();
  expect(screen.getByText("250 / 1.000")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Bearbeiten" }));
  expect(screen.getByLabelText("MEA (Miteigentumsanteil)")).toHaveValue("250");
});

it("confirms the WEG scale through the existing action and refreshes the prompt", async () => {
  renderMeaProperty("WEG", []);
  vi.spyOn(endpoints, "confirmMeaScale").mockResolvedValue({} as never);
  await screen.findByRole("heading", { name: "MEA-Skala bestätigen" });
  vi.mocked(endpoints.getProperty).mockResolvedValue({
    id: "property", name: "Musterhaus", management_type: "WEG", fiscal_year_start_month: 1,
    mea_scale_status: "CONFIRMED", mea_denominator: 1000,
  } as never);
  fireEvent.change(screen.getByLabelText("Nenner *"), { target: { value: "1000" } });
  fireEvent.click(screen.getByRole("button", { name: "MEA-Skala bestätigen" }));
  expect(await screen.findByRole("status")).toHaveTextContent("MEA-Skala gespeichert.");
  expect(endpoints.confirmMeaScale).toHaveBeenCalledWith("property", 1000);
  expect(screen.queryByRole("heading", { name: "MEA-Skala bestätigen" })).not.toBeInTheDocument();
});

it("keeps MEA confirmation and unit editing unavailable to read-only users", async () => {
  renderMeaProperty("WEG", ["250.000000"], "LEGACY_UNCONFIRMED", "READ_ONLY");
  await screen.findByRole("heading", { name: "Musterhaus" });
  expect(screen.queryByRole("heading", { name: "MEA-Skala bestätigen" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Neue Einheit" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Bearbeiten" })).not.toBeInTheDocument();
});

it("keeps the property and panels while a saved unit refreshes", async () => {
  let finish!: (value: never) => void;
  vi.spyOn(endpoints, "createUnit").mockResolvedValue({ id: "new-unit" } as never);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter></AuthCtx.Provider>);
  const panel = await screen.findByRole("region", { name: "Zähler" });
  vi.mocked(endpoints.getProperty).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  vi.mocked(endpoints.listUnits).mockResolvedValue([{ id: "new-unit", number: "42", location: "Gartenflügel", usage_type: "WOHNUNG" }] as never);
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Einheit" }));
  fireEvent.change(screen.getByLabelText("Nummer *"), { target: { value: "42" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  // The confirmation stands in the units section, below its heading, not above the property.
  expect(screen.getByRole("heading", { name: "Einheiten" }).compareDocumentPosition(screen.getByRole("status")) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByRole("heading", { name: "T30 Haus" })).toBeVisible();
  expect(panel).toBeInTheDocument();
  await act(async () => finish({ id: "property", name: "T30 Haus", management_type: "MIET", fiscal_year_start_month: 1 } as never));
  expect(await screen.findByRole("link", { name: "42" })).toBeVisible();
});

it("shows a rejected unit number at the field and saves after shortening it", async () => {
  renderMeaProperty("MIET", [null]);
  const message = "Die Bezeichnung darf höchstens 50 Zeichen lang sein.";
  const validNumber = "Ä".repeat(50);
  const tooLong = validNumber + "X";
  const update = vi.spyOn(endpoints, "updateUnit")
    .mockRejectedValueOnce(new ApiError(422, message, "unit_number_too_long"))
    .mockResolvedValueOnce({ number: validNumber } as Unit);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  const input = screen.getByRole("textbox", { name: "Nummer *" });
  fireEvent.change(input, { target: { value: tooLong } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByText(message)).toBeVisible();
  expect(input).toHaveAccessibleDescription(message);
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveValue(tooLong);
  expect(update).toHaveBeenNthCalledWith(1, "unit-0", expect.objectContaining({ number: tooLong }));

  fireEvent.change(input, { target: { value: validNumber } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  expect(update).toHaveBeenNthCalledWith(2, "unit-0", expect.objectContaining({ number: validNumber }));
  expect(screen.queryByRole("heading", { name: "Einheit bearbeiten" })).not.toBeInTheDocument();
});

it("keeps a refused duplicate number in the new unit form for correction", async () => {
  renderMeaProperty("MIET", [null]);
  const message = "Eine Einheit mit dieser Nummer gibt es in diesem Objekt schon.";
  vi.spyOn(endpoints, "createUnit")
    .mockRejectedValueOnce(new ApiError(409, message, "duplicate_unit_number"))
    .mockResolvedValueOnce({ id: "new-unit" } as Unit);
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  const input = screen.getByRole("textbox", { name: "Nummer *" });
  fireEvent.change(input, { target: { value: "1" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(input).toHaveAccessibleDescription(message);
  expect(input).toHaveValue("1");

  fireEvent.change(input, { target: { value: "2" } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
});

it("saves a location edit without resubmitting legacy negative areas", async () => {
  const unit: Unit = {
    id: "unit-0", property_id: "property", number: "1", location: "Gartenflügel",
    usage_type: "WOHNUNG", area: "-12.50", heated_area: "-4.00", mea: null, building_part: "",
  };
  vi.mocked(endpoints.listUnits).mockResolvedValueOnce([unit]);
  renderMeaProperty("MIET", [null]);
  const update = vi.spyOn(endpoints, "updateUnit").mockImplementation(async (_id, body) => {
    if ("area" in body || "heated_area" in body) {
      throw new ApiError(422, "Fläche: Bitte eine Zahl wie 75,50 eingeben.", "invalid_unit_area");
    }
    const saved = { ...unit, location: body.location ?? unit.location };
    vi.mocked(endpoints.listUnits).mockResolvedValue([saved]);
    return saved;
  });
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  expect(screen.getByRole("textbox", { name: "Fläche (m²)" })).toHaveValue("-12,50");
  expect(screen.getByRole("textbox", { name: "Beheizte Fläche (m²)" })).toHaveValue("-4,00");
  fireEvent.change(screen.getByRole("textbox", { name: "Lage" }), { target: { value: "Vorderhaus" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));

  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  expect(update).toHaveBeenCalledWith("unit-0", expect.objectContaining({ location: "Vorderhaus" }));
  expect(await screen.findByRole("cell", { name: "Vorderhaus" })).toBeVisible();
  expect(screen.getByRole("cell", { name: /^-12,50\sm²$/ })).toBeVisible();
  expect(screen.getByRole("cell", { name: /^-4,00\sm²$/ })).toBeVisible();
});

it.each([
  ["area", "Fläche (m²)", "Beheizte Fläche (m²)", "Fläche"],
  ["heated_area", "Beheizte Fläche (m²)", "Fläche (m²)", "Beheizte Fläche"],
])("keeps an invalid %s editable and associates the server explanation", async (field, label, otherLabel, name) => {
  renderMeaProperty("MIET", [null]);
  const message = `${name}: Bitte eine Zahl wie 75,50 mit höchstens zwei Nachkommastellen eingeben.`;
  const update = vi.spyOn(endpoints, "updateUnit")
    .mockRejectedValueOnce(new ApiError(422, message, `invalid_unit_${field}`))
    .mockResolvedValueOnce({ id: "unit-0" } as Unit);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  const input = screen.getByRole("textbox", { name: label });
  fireEvent.change(input, { target: { value: "abc" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByText(message)).toBeVisible();
  expect(input).toHaveAccessibleDescription(message);
  expect(input).toHaveValue("abc");
  expect(screen.getByRole("textbox", { name: otherLabel })).not.toHaveAccessibleDescription();

  fireEvent.change(input, { target: { value: "75,50" } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  expect(update).toHaveBeenLastCalledWith("unit-0", expect.objectContaining({ [field]: "75.50" }));
});

// The API's refusal as it comes over the wire, read by the real client.
function refuseWrites(status: number, code: string, message: string) {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(() => Promise.resolve(new Response(
    JSON.stringify({ detail: { code, message } }), { status, headers: { "Content-Type": "application/json" } }))));
}

it("associates the integer refusal with the MEA field", async () => {
  renderMeaProperty("WEG", [], "CONFIRMED");
  const message = "Der MEA-Anteil muss eine ganze Zahl sein, die nur aus Ziffern besteht, zum Beispiel 250.";
  refuseWrites(422, "MEA_MUST_BE_INTEGER", message);
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Nummer *" }), { target: { value: "1" } });
  const input = screen.getByRole("textbox", { name: "MEA (Miteigentumsanteil)" });
  fireEvent.change(input, { target: { value: "1,5" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await screen.findByText(message);
  expect(input).toHaveAccessibleDescription(message);
  expect(screen.queryByText(/MEA_MUST_BE_INTEGER/)).not.toBeInTheDocument();
});

it("shows the German sentence of a refused MEA scale confirmation", async () => {
  renderMeaProperty("WEG", []);
  const message = "Die MEA-Skala dieses Objekts wurde inzwischen geändert. Bitte laden Sie die Seite neu.";
  refuseWrites(409, "MEA_SCALE_STATUS_CHANGED", message);
  await screen.findByRole("heading", { name: "MEA-Skala bestätigen" });
  fireEvent.change(screen.getByLabelText("Nenner *"), { target: { value: "1000" } });
  fireEvent.click(screen.getByRole("button", { name: "MEA-Skala bestätigen" }));
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.queryByText(/MEA_SCALE_STATUS_CHANGED/)).not.toBeInTheDocument();
});

// #1058: "1.000" typed for one thousand is refused by the API, which answers with the sentence; the form shows it at the field.
it("shows a refused MEA of a new unit at its field and saves the number written without the dot", async () => {
  renderMeaProperty("WEG", [], "CONFIRMED");
  const message = "Der MEA-Anteil „1.000“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl ohne Punkt: 1000.";
  const create = vi.spyOn(endpoints, "createUnit")
    .mockRejectedValueOnce(new ApiError(422, message, "unit_mea_thousands_dot"))
    .mockResolvedValueOnce({ id: "new-unit" } as Unit);
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Nummer *" }), { target: { value: "1" } });
  const input = screen.getByRole("textbox", { name: "MEA (Miteigentumsanteil)" });
  fireEvent.change(input, { target: { value: "1.000" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getAllByText(message)).toHaveLength(1); // at the field, not again in the line above the page
  expect(input).toHaveAccessibleDescription(message);
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveValue("1.000");
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ mea: "1.000" }));
  expect(screen.queryByRole("status")).not.toBeInTheDocument();

  fireEvent.change(input, { target: { value: "1000" } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  expect(input).toHaveAttribute("aria-invalid", "false");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  expect(create).toHaveBeenLastCalledWith(expect.objectContaining({ mea: "1000" }));
});

it("shows a refused MEA of an existing unit at its field", async () => {
  renderMeaProperty("WEG", ["250.000000"], "CONFIRMED");
  const message = "Der MEA-Anteil „10.000“ enthält einen Punkt. Schreiben Sie ihn als ganze Zahl ohne Punkt: 10000.";
  const update = vi.spyOn(endpoints, "updateUnit")
    .mockRejectedValueOnce(new ApiError(422, message, "unit_mea_thousands_dot"))
    .mockResolvedValueOnce({ id: "unit-0" } as Unit);
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  const input = screen.getByRole("textbox", { name: "MEA (Miteigentumsanteil)" });
  fireEvent.change(input, { target: { value: "10.000" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.getAllByText(message)).toHaveLength(1);
  expect(input).toHaveAccessibleDescription(message);
  expect(input).toHaveValue("10.000");
  expect(screen.getByRole("heading", { name: "Einheit bearbeiten" })).toBeVisible();

  fireEvent.change(input, { target: { value: "300" } });
  expect(screen.queryByText(message)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
  expect(update).toHaveBeenLastCalledWith("unit-0", expect.objectContaining({ mea: "300" }));
});

// The API lists a stored MEA with six decimals, which it no longer reads back as a typed MEA: the form opens a whole number.
it.each([["250.000000", "250"], ["1000.000000", "1000"], ["0.000000", "0"], ["250", "250"]])(
  "opens the stored MEA %s as %s and saves another field with that whole number", async (stored, shown) => {
    renderMeaProperty("WEG", [stored], "CONFIRMED");
    const update = vi.spyOn(endpoints, "updateUnit").mockResolvedValue({ id: "unit-0" } as Unit);
    fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
    expect(screen.getByRole("textbox", { name: "MEA (Miteigentumsanteil)" })).toHaveValue(shown);
    fireEvent.change(screen.getByRole("textbox", { name: "Lage" }), { target: { value: "Vorderhaus" } });
    fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("status")).toHaveTextContent("Einheit gespeichert.");
    expect(update).toHaveBeenCalledWith("unit-0", expect.objectContaining({ location: "Vorderhaus", mea: shown }));
  },
);

it.each([["OWNER_ADMIN", true], ["CLERK", true], ["READ_ONLY", false], ["UNKNOWN", false]] as const)(
  "binds the property meter panel without a unit and with role %s", async (role, canWrite) => {
    render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "user", organization_id: "org", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
      <MemoryRouter initialEntries={["/objekte/property"]}>
        <Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes>
      </MemoryRouter>
    </AuthCtx.Provider>);
    const panel = await screen.findByRole("region", { name: "Zähler" });
    expect(panel).toHaveAttribute("data-property", "property");
    expect(panel).not.toHaveAttribute("data-unit");
    expect(panel).toHaveAttribute("data-can-write", String(canWrite));
  },
);

it.each([["OWNER_ADMIN", true], ["CLERK", true], ["READ_ONLY", false], ["UNKNOWN", false]] as const)("T37 binds loaded property documents for %s", async (role, canWrite) => {
  vi.mocked(endpoints.getProperty).mockResolvedValue({ id: "loaded-property", name: "Loaded", management_type: "MIET", fiscal_year_start_month: 1 } as never);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
  const panel = await screen.findByRole("region", { name: "Dokumente" });
  expect(panel).toHaveAttribute("data-property", "loaded-property"); expect(panel).not.toHaveAttribute("data-unit"); expect(panel).toHaveAttribute("data-can-write", String(canWrite));
});

it("T37 ignores a late property response after changing the route", async () => {
  let resolveOld!: (value: Awaited<ReturnType<typeof endpoints.getProperty>>) => void;
  vi.mocked(endpoints.getProperty).mockReturnValueOnce(new Promise((resolve) => { resolveOld = resolve; })).mockResolvedValue({ id: "new-property", name: "Neues Haus", management_type: "MIET", fiscal_year_start_month: 1 } as never);
  render(<AuthCtx.Provider value={{ loading: false, session: null, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/objekte/property"]}>
    <Link to="/objekte/new-property">Anderes Objekt</Link><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes>
  </MemoryRouter></AuthCtx.Provider>);
  fireEvent.click(screen.getByRole("link", { name: "Anderes Objekt" }));
  await screen.findByRole("heading", { name: "Neues Haus" });
  await act(async () => resolveOld({ id: "property", name: "Altes Haus", management_type: "MIET", fiscal_year_start_month: 1 } as never));
  expect(screen.getByRole("region", { name: "Dokumente" })).toHaveAttribute("data-property", "new-property");
  expect(screen.queryByRole("heading", { name: "Altes Haus" })).not.toBeInTheDocument();
});

it.each(["CLERK", "OWNER_ADMIN", "READ_ONLY", "UNKNOWN"])("T42 offers context task creation only to writers (%s), with loaded IDs", async role => {
  vi.mocked(endpoints.getProperty).mockResolvedValue({ id: "loaded/p&1", name: "Loaded", management_type: "MIET", fiscal_year_start_month: 1 } as never);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/objekte/route-id"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter></AuthCtx.Provider>);
  await screen.findByRole("heading", { name: "Loaded" });
  const link = screen.queryByRole("link", { name: "Aufgabe anlegen" });
  if (role === "CLERK" || role === "OWNER_ADMIN") {
    expect(link).toHaveAttribute("href", "/aufgaben?property_id=loaded%2Fp%261&create=1");
  } else expect(link).toBeNull();
});

// The block „Dokumente & Wissen“ counts the knowledge documents of the property (what the answers rest on);
// the list „Dokumente“ below it holds the files uploaded to the property. A declaration import adds the
// first and not the second, so one word must not name both.
function knowledgeOverview(documents: number, rules: number): PropertyKnowledgeOverview {
  return {
    property_id: "property",
    documents: Array.from({ length: documents }, (_, index) => ({
      id: `document-${index}`, doc_type: "DECLARATION", title: `Teilungserklärung ${index + 1}`,
      document_date: null, deed_reference: null, page_count: 12, archived_at: null,
    })),
    document_relations: [],
    rules_by_topic: rules ? { HEATING: Array.from({ length: rules }, (_, index) => ({ id: `rule-${index}` })) } as never : {},
    open_rule_topics: [],
  };
}

async function renderKnowledgeBlock(documents: number, rules: number) {
  vi.mocked(endpoints.getPropertyKnowledge).mockResolvedValue(knowledgeOverview(documents, rules));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
  return screen.findByRole("region", { name: "Dokumente & Wissen" });
}

it.each([
  [1, 0, "1 Quelldokument · 0 Regeln"],
  [2, 1, "2 Quelldokumente · 1 Regel"],
  [0, 0, "0 Quelldokumente · 0 Regeln"],
  [1, 3, "1 Quelldokument · 3 Regeln"],
])("counts %i knowledge documents and %i rules in the singular or plural: %s", async (documents, rules, expected) => {
  const block = await renderKnowledgeBlock(documents, rules);
  expect(within(block).getByText(expected)).toBeVisible();
});

it("names the counted documents differently from the list below and says where to find them", async () => {
  const block = await renderKnowledgeBlock(1, 0);
  expect(within(block).queryByText(/\d+ Dokumente?\b/)).not.toBeInTheDocument();
  expect(within(block).getByText(
    "Die Quelldokumente finden Sie unter „Dokumente & Wissen öffnen“. Die Liste „Dokumente“ weiter unten zeigt die zu diesem Objekt hochgeladenen Dateien.",
  )).toBeVisible();
  expect(within(block).getByRole("link", { name: "Dokumente & Wissen öffnen" })).toHaveAttribute("href", "/objekte/property/wissen");
  const list = screen.getByRole("region", { name: "Dokumente" });
  expect(block).not.toContainElement(list);
  expect(block.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

// #610: the unit list leads to the unit's ownership form (the page opens it for this address).
it.each<[ManagementType, string, boolean]>([
  ["WEG", "CLERK", true], ["MISCH", "OWNER_ADMIN", true], ["SEV", "CLERK", true],
  ["MIET", "CLERK", false], ["WEG", "READ_ONLY", false],
])("offers 'Eigentümer zuweisen' per unit of a %s object to %s: %s", async (managementType, role, offered) => {
  renderMeaProperty(managementType, ["500.000000", "500.000000"], "CONFIRMED", role);
  await screen.findByRole("heading", { name: "Musterhaus" });
  const links = screen.queryAllByRole("link", { name: /^Eigentümer zuweisen/ });
  if (!offered) return expect(links).toHaveLength(0);
  // The unit is part of the name, so the rows of a long list are told apart by a screen reader.
  expect(links.map(link => link.getAttribute("aria-label"))).toEqual(["Eigentümer zuweisen, Einheit 1", "Eigentümer zuweisen, Einheit 2"]);
  expect(links.map(link => link.getAttribute("href"))).toEqual([
    "/objekte/property/einheiten/unit-0?eigentum=neu", "/objekte/property/einheiten/unit-1?eigentum=neu",
  ]);
  expect(screen.getByRole("link", { name: "Eigentümer zuweisen, Einheit 2" })).toHaveTextContent("Eigentümer zuweisen");
});

it.each([
  ["WEG", "OWNER_ADMIN", "true"], ["MISCH", "OWNER_ADMIN", "true"], ["WEG", "CLERK", "false"], ["WEG", "READ_ONLY", "false"],
])("shows the owners' reminder fees of a %s property to a %s, editable: %s", async (type, role, editable) => {
  renderMeaProperty(type as ManagementType, [], "CONFIRMED", role);
  const section = await screen.findByLabelText("Mahngebühren für Eigentümer");
  expect(section).toHaveAttribute("data-property", "property");
  expect(section).toHaveAttribute("data-can-edit", editable);
});

it.each(["MIET", "SEV"])("shows no owners' reminder fees on a %s property", async type => {
  renderMeaProperty(type as ManagementType, [], "CONFIRMED", "OWNER_ADMIN");
  await screen.findByRole("heading", { name: "Objektdaten" });
  expect(screen.queryByLabelText("Mahngebühren für Eigentümer")).toBeNull();
});

it("renders the owners' reminder fee card once after the page re-renders and logs no duplicate-key warning (#1054)", async () => {
  const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);
  try {
    renderMeaProperty("WEG", [], "CONFIRMED", "OWNER_ADMIN");
    await screen.findByLabelText("Mahngebühren für Eigentümer");
    expect(screen.getAllByLabelText("Mahngebühren für Eigentümer")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "+ Neue Einheit" }));
    expect(await screen.findByRole("heading", { name: "Neue Einheit anlegen" })).toBeVisible();
    expect(logged.mock.calls.filter(call => /same key/i.test(String(call[0])))).toEqual([]);
    expect(screen.getAllByLabelText("Mahngebühren für Eigentümer")).toHaveLength(1);
    expect(screen.getAllByLabelText("Zähler")).toHaveLength(1);
  } finally {
    logged.mockRestore();
  }
});

it.each(["CLERK", "READ_ONLY"])("jumps from the header to the unit list and moves keyboard focus there (#1102, %s)", async (role) => {
  const scrollIntoView = vi.fn();
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: scrollIntoView });
  try {
    renderMeaProperty("WEG", ["250.000000", "750.000000"], "CONFIRMED", role);
    const title = await screen.findByRole("heading", { name: "Musterhaus" });
    const jump = screen.getByRole("link", { name: "Zu den Einheiten" });
    const documents = screen.getByRole("region", { name: "Dokumente" });
    const units = screen.getByRole("heading", { name: "Einheiten" });
    expect(title.compareDocumentPosition(jump) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(jump.compareDocumentPosition(documents) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(jump).toHaveAttribute("href", `#${units.id}`);

    fireEvent.click(jump);

    expect(units).toHaveFocus();
    expect(scrollIntoView.mock.contexts).toEqual([units]);
    expect(screen.getByRole("link", { name: "1" })).toHaveAttribute("href", "/objekte/property/einheiten/unit-0");
    expect(documents).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Zähler" })).toBeInTheDocument();
  } finally {
    delete (HTMLElement.prototype as { scrollIntoView?: unknown }).scrollIntoView;
  }
});

// #1401: a long unit form is left by its buttons, so a refusal without a field stands right above them.
it.each([
  "Bitte bestätigen Sie die MEA-Skala des Objekts, bevor Sie MEA-Anteile speichern.",
  "Eine Eingabe ist zu lang. Bitte kürzen Sie sie.",
])("shows the refusal of the unit form inside the form, above its buttons: %s", async message => {
  const scroll = watchScrolls();
  renderMeaProperty("WEG", ["250.000000"], "CONFIRMED");
  vi.spyOn(endpoints, "createUnit").mockRejectedValueOnce(new ApiError(409, message));
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  const save = screen.getByRole("button", { name: "Speichern" });
  fireEvent.change(screen.getByLabelText("Nummer *"), { target: { value: "2" } });
  fireEvent.click(save);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(message);
  expect(save.closest("form")).toContainElement(alert);
  expect(alert.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
});

it("limits the unit's texts to what the API stores", async () => {
  renderMeaProperty("WEG", [], "CONFIRMED");
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  expect(screen.getByLabelText("Nummer *")).toHaveAttribute("maxlength", "50");
  expect(screen.getByLabelText("Lage")).toHaveAttribute("maxlength", "255");
  expect(screen.getByLabelText("Gebäudeteil")).toHaveAttribute("maxlength", "255");
});

it("shows the refusal of the MEA scale in its card", async () => {
  const scroll = watchScrolls();
  renderMeaProperty("WEG", []);
  const message = "Die MEA-Skala dieses Objekts wurde inzwischen geändert. Bitte laden Sie die Seite neu.";
  refuseWrites(409, "MEA_SCALE_STATUS_CHANGED", message);
  await screen.findByRole("heading", { name: "MEA-Skala bestätigen" });
  fireEvent.change(screen.getByLabelText("Nenner *"), { target: { value: "1000" } });
  const confirm = screen.getByRole("button", { name: "MEA-Skala bestätigen" });
  fireEvent.click(confirm);
  const alert = await screen.findByRole("alert");
  expect(confirm.closest(".card")).toContainElement(alert);
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
});

it("keeps what was typed when the button of the open unit form is pressed again, and returns the focus to it", async () => {
  renderMeaProperty("MIET", [null, null]);
  const [first, second] = await screen.findAllByRole("button", { name: "Bearbeiten" });
  fireEvent.click(first);
  fireEvent.change(screen.getByLabelText("Lage"), { target: { value: "Dachgeschoss" } });
  fireEvent.click(first);
  expect(screen.getByLabelText("Lage")).toHaveValue("Dachgeschoss");
  expect(screen.getByLabelText("Nummer *")).toHaveFocus();
  fireEvent.click(second);
  expect(screen.getByLabelText("Nummer *")).toHaveValue("2");
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(second).toHaveFocus();
  const add = screen.getByRole("button", { name: "+ Neue Einheit" });
  fireEvent.click(add);
  fireEvent.change(screen.getByLabelText("Nummer *"), { target: { value: "7" } });
  fireEvent.click(add);
  expect(screen.getByLabelText("Nummer *")).toHaveValue("7");
  fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(add).toHaveFocus();
});

it("returns the focus to the row's button after the unit is saved", async () => {
  renderMeaProperty("MIET", [null]);
  vi.spyOn(endpoints, "updateUnit").mockResolvedValue({ id: "unit-0" } as Unit);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  fireEvent.click(edit);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await screen.findByRole("status");
  // The focus goes back a moment after the form has left, so it is awaited like the confirmation.
  await waitFor(() => expect(edit).toHaveFocus());
});

it("writes the unit of every area in the unit list and of the total", async () => {
  vi.mocked(endpoints.getProperty).mockResolvedValue({
    id: "property", name: "T30 Haus", management_type: "MIET", fiscal_year_start_month: 1, total_area: "1234.50",
  } as never);
  vi.mocked(endpoints.listUnits).mockResolvedValue([{ id: "u", property_id: "property", number: "9", location: "", usage_type: "WOHNUNG",
    area: "85.50", heated_area: null, mea: null, building_part: "" } as Unit]);
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
  const row = (await screen.findByRole("link", { name: "9" })).closest("tr")!;
  expect(row.cells[3].textContent).toBe("85,50\u00a0m²");
  expect(row.cells[4].textContent).toBe("—");
  const total = screen.getByRole("rowheader", { name: "Gesamtfläche" }).closest("tr")!;
  expect(total.cells[1].textContent).toBe("1.234,50\u00a0m²");
  expect(screen.queryByText("Gesamtfläche (m²)")).not.toBeInTheDocument();
});

it("keeps the way back and the title when the property cannot be loaded", async () => {
  vi.mocked(endpoints.getProperty).mockRejectedValue(new ApiError(500, "Interner Fehler"));
  render(<AuthCtx.Provider value={{ loading: false, session: { user_id: "u", organization_id: "o", role: "CLERK" }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}>
    <MemoryRouter initialEntries={["/objekte/property"]}><Routes><Route path="/objekte/:propertyId" element={<PropertyDetailPage />} /></Routes></MemoryRouter>
  </AuthCtx.Provider>);
  expect(await screen.findByRole("heading", { level: 1, name: "Objekt" })).toBeVisible();
  expect(screen.getByRole("link", { name: /Alle Objekte/ })).toHaveAttribute("href", "/objekte");
  expect(screen.getByRole("alert")).toHaveTextContent("Interner Fehler");
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(endpoints.getProperty).toHaveBeenCalledTimes(2);
});

it("says that the server cannot be reached when a unit cannot be saved", async () => {
  renderMeaProperty("MIET", [null]);
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  fireEvent.change(screen.getByLabelText("Nummer *"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
});

it("puts the buttons of a unit row at its right edge", async () => {
  renderMeaProperty("MIET", [null], "LEGACY_UNCONFIRMED", "CLERK");
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  expect(edit.parentElement).toHaveClass("actions", "justify-end");
});

/** jsdom has no `scrollIntoView`: the calls are recorded, each with the element it scrolled. */
function watchScrolls() {
  const scroll = vi.fn();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scroll });
  return scroll;
}
afterEach(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });

// -- #1401: what a press asks for is on the screen ------------------------------------------

it("brings the start of the open unit form to the top on the second press and focuses its first field", async () => {
  const scroll = watchScrolls();
  renderMeaProperty("MIET", [null]);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  fireEvent.click(edit);
  expect(scroll).not.toHaveBeenCalled();
  fireEvent.click(edit);
  const form = screen.getByRole("heading", { name: "Einheit bearbeiten" }).closest(".card");
  expect(scroll.mock.contexts).toEqual([form]);
  expect(scroll).toHaveBeenCalledWith({ block: "start" });
  expect(screen.getByLabelText("Nummer *")).toHaveFocus();
});

it.each([
  [409, "duplicate_unit_number", "Diese Nummer ist in diesem Objekt bereits vergeben.", "Nummer *"],
  [422, "invalid_unit_area", "Bitte geben Sie die Fläche als Zahl ein.", "Fläche (m²)"],
  [422, "unit_mea_thousands_dot", "Bitte schreiben Sie den Anteil ohne Punkt.", "MEA (Miteigentumsanteil)"],
])("focuses the refused field of a unit save and brings its message into view: %s %s", async (status, code, message, label) => {
  const scroll = watchScrolls();
  renderMeaProperty("WEG", [], "CONFIRMED");
  vi.spyOn(endpoints, "createUnit").mockRejectedValue(new ApiError(status, message, code));
  fireEvent.click(await screen.findByRole("button", { name: "+ Neue Einheit" }));
  fireEvent.change(screen.getByLabelText("Nummer *"), { target: { value: "1" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  const alert = await screen.findByRole("alert");
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
  expect(scroll).toHaveBeenLastCalledWith({ block: "nearest" });
  expect(screen.getByLabelText(label)).toHaveFocus();
});
