import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { PersonDetailPage } from "./PersonDetailPage";
import * as endpoints from "../api/endpoints";
import { ApiError } from "../api/client";
import type { OwnershipRecord, Person, Property, Unit } from "../api/types";

vi.mock("../components/AttachmentsPanel", () => ({
  AttachmentsPanel: ({ propertyId, unitId, personId, canWrite }: { propertyId?: string; unitId?: string; personId?: string; canWrite: boolean }) =>
    <section aria-label="Dokumente" data-property={propertyId} data-unit={unitId} data-person={personId} data-can-write={String(canWrite)} />,
}));

const authRole = vi.hoisted(() => ({ value: "CLERK", get role() { return this.value; } }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: authRole }) }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); authRole.value = "CLERK"; });
const person: Person = { id: "one", first_name: "Private", last_name: "Contact", company_name: null,
  email: "private@example.test", phone: null, street: "", zip_code: "", city: "", iban: null, bic: null,
  bank_name: null, can_prepare: false, can_export: false };
function profiles() {
  vi.spyOn(endpoints, "listOwnerProfiles").mockResolvedValue([]);
  vi.spyOn(endpoints, "listTenantProfiles").mockResolvedValue([]);
  vi.spyOn(endpoints, "listVendors").mockResolvedValue([]);
}
function show() {
  render(<MemoryRouter initialEntries={["/personen/one"]}><Link to="/personen/two">Other contact</Link>
    <Routes><Route path="/personen/:personId" element={<PersonDetailPage />} /></Routes></MemoryRouter>);
}
it("keeps contact data while refreshing a saved tenant designation", async () => {
  profiles();
  let finish!: (value: Person) => void;
  const get = vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true });
  vi.spyOn(endpoints, "createTenantProfile").mockResolvedValue({ id: "tenant" } as never);
  show();
  const panel = await screen.findByRole("region", { name: "Dokumente" });
  get.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  vi.mocked(endpoints.listTenantProfiles).mockResolvedValue([{ id: "tenant", person_id: "one" }] as never);
  fireEvent.click(screen.getByRole("button", { name: "Als Mieter kennzeichnen" }));
  expect(await screen.findByRole("status")).toHaveTextContent("Mieterprofil gespeichert.");
  expect(screen.getByText("private@example.test")).toBeVisible();
  expect(panel).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Als Mieter kennzeichnen" })).not.toBeInTheDocument();
  expect(endpoints.createTenantProfile).toHaveBeenCalledOnce();
  await act(async () => finish({ ...person, can_prepare: true }));
  expect(await screen.findByText("Mieter", { exact: true })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Als Mieter kennzeichnen" })).not.toBeInTheDocument();
});

it("retains useful contact data after a failed refresh and reports the failure", async () => {
  profiles();
  const get = vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true });
  vi.spyOn(endpoints, "createTenantProfile").mockResolvedValue({ id: "tenant" } as never);
  show(); await screen.findByRole("heading", { name: "Private Contact" });
  get.mockRejectedValueOnce(new Error("Nachladen fehlgeschlagen"));
  fireEvent.click(screen.getByRole("button", { name: "Als Mieter kennzeichnen" }));
  await screen.findByText("Error: Nachladen fehlgeschlagen");
  expect(screen.getByText("private@example.test")).toBeVisible();
  expect(screen.queryByText("Mieterprofil gespeichert.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Als Mieter kennzeichnen" })).not.toBeInTheDocument();
});

it("does not confirm a failed tenant designation", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true });
  vi.spyOn(endpoints, "createTenantProfile").mockRejectedValue(new Error("Speichern fehlgeschlagen"));
  show(); fireEvent.click(await screen.findByRole("button", { name: "Als Mieter kennzeichnen" }));
  await screen.findByText("Error: Speichern fehlgeschlagen");
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Als Mieter kennzeichnen" })).toBeEnabled();
});
it("does not offer profile writes for a readable contact without preparation rights", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue(person); show();
  await screen.findByRole("heading", { name: "Private Contact" });
  expect(screen.queryByRole("button", { name: /kennzeichnen/ })).not.toBeInTheDocument();
  expect(screen.getByText("private@example.test")).toBeVisible();
});
it("clears prior contact values when the next contact is inaccessible", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValueOnce(person).mockRejectedValue(new Error("Contact not accessible"));
  show(); await screen.findByRole("heading", { name: "Private Contact" });
  fireEvent.click(screen.getByRole("link", { name: "Other contact" }));
  await screen.findByText("Error: Contact not accessible");
  expect(screen.queryByText("private@example.test")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Private Contact" })).not.toBeInTheDocument();
});

it("T37 adds person documents without inventing a property or replacing contact grants", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue(person); show();
  const panel = await screen.findByRole("region", { name: "Dokumente" });
  expect(panel).toHaveAttribute("data-person", "one"); expect(panel).not.toHaveAttribute("data-property");
  expect(panel).toHaveAttribute("data-can-write", "false"); expect(screen.getByText("private@example.test")).toBeVisible();
  expect(screen.getByRole("heading", { name: "Rollen / Profile" })).toBeVisible();
});
it("T37 permits document preparation only with the existing person preparation grant", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true }); show();
  expect(await screen.findByRole("region", { name: "Dokumente" })).toHaveAttribute("data-can-write", "true");
});

it.each(["READ_ONLY", "UNKNOWN"])("T37 keeps document actions read-only for person role %s even with a prepare flag", async (role) => {
  authRole.value = role; profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true }); show();
  expect(await screen.findByRole("region", { name: "Dokumente" })).toHaveAttribute("data-can-write", "false");
});


it("clears retained contact values when a refresh confirms lost access", async () => {
  profiles();
  const get = vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true });
  vi.spyOn(endpoints, "createTenantProfile").mockResolvedValue({ id: "tenant" } as never);
  show(); await screen.findByRole("heading", { name: "Private Contact" });
  get.mockRejectedValueOnce(new ApiError(403, "Zugriff verweigert"));
  fireEvent.click(screen.getByRole("button", { name: "Als Mieter kennzeichnen" }));
  await screen.findByText(/Zugriff verweigert/);
  expect(screen.queryByText("private@example.test")).not.toBeInTheDocument();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

// "Eigentümer von Einheiten" (#610): the way from an owner to the unit's existing ownership form.
function Where() { const here = useLocation(); return <p data-testid="where">{here.pathname}{here.search}</p>; }
const sonnenhof = { id: "property", name: "Sonnenhof", management_type: "WEG" } as Property;
const mietshaus = { id: "rental", name: "Mietshaus", management_type: "MIET" } as Property;
const unitIn = (id: string, property_id: string, number: string): Unit => ({ id, property_id, number, location: "", area: null,
  heated_area: null, usage_type: "WOHNUNG", mea: null, building_part: "" });
const owned = (id: string, unit_id: string, extra: Partial<OwnershipRecord> = {}): OwnershipRecord => ({ id, unit_id,
  owner_profile_id: "owner-one", valid_from: "2020-01-01", valid_to: null, mea_share: null, ...extra });
function asOwner(rows: OwnershipRecord[] = [], canPrepare = true) {
  vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: canPrepare });
  vi.spyOn(endpoints, "listOwnerProfiles").mockResolvedValue([{ id: "owner-one", person_id: "one", notes: "" }]);
  vi.spyOn(endpoints, "listTenantProfiles").mockResolvedValue([]);
  vi.spyOn(endpoints, "listVendors").mockResolvedValue([]);
  vi.spyOn(endpoints, "listProperties").mockResolvedValue([sonnenhof, mietshaus]);
  vi.spyOn(endpoints, "listUnits").mockResolvedValue([unitIn("unit-1", "property", "1"), unitIn("unit-2", "property", "2"), unitIn("unit-rent", "rental", "7")]);
  vi.spyOn(endpoints, "listOwnership").mockResolvedValue(rows);
}
function showWithUnitPage() {
  render(<MemoryRouter initialEntries={["/personen/one"]}><Routes>
    <Route path="/personen/:personId" element={<PersonDetailPage />} />
    <Route path="/objekte/:propertyId/einheiten/:unitId" element={<Where />} />
  </Routes></MemoryRouter>);
}

// Ownership rows of a property data area the viewer may not read are filtered out by the API: an empty list is
// not proof that the person owns no unit, so the hint says only what the viewer sees.
const NOTHING_VISIBLE = "Für Sie ist keine Einheit sichtbar, die dieser Person als Eigentümer zugeordnet ist.";
it("does not claim that the person owns no unit when no ownership row is visible", async () => {
  asOwner(); show();
  const card = await screen.findByRole("region", { name: "Eigentümer von Einheiten" });
  const hint = await within(card).findByText(/Einheit/, { selector: ".empty-hint" });
  expect(hint).toHaveTextContent(NOTHING_VISIBLE);
  expect(hint.textContent).not.toMatch(/noch keiner Einheit/);
});

it("leads an owner without a unit to the ownership form of the chosen unit", async () => {
  asOwner(); showWithUnitPage();
  const card = await screen.findByRole("region", { name: "Eigentümer von Einheiten" });
  expect(await within(card).findByText(NOTHING_VISIBLE)).toBeVisible();
  const unit = within(card).getByRole("combobox", { name: "Einheit *" });
  expect(within(nativeSelect(unit)).getAllByRole("option", { hidden: true }).map(option => option.textContent)).toEqual(["-- wählen --", "Einheit 1 · Sonnenhof", "Einheit 2 · Sonnenhof"]);
  const groups = within(nativeSelect(unit)).getAllByRole("group", { hidden: true });
  expect(groups.map(group => group.getAttribute("label"))).toEqual(["Sonnenhof"]);
  expect(within(groups[0]).getAllByRole("option", { hidden: true })).toHaveLength(2);
  fireEvent.click(within(card).getByRole("button", { name: "Eigentum zuordnen" }));
  expect(screen.queryByTestId("where")).not.toBeInTheDocument();
  chooseOption(unit, "unit-2");
  fireEvent.click(within(card).getByRole("button", { name: "Eigentum zuordnen" }));
  expect(await screen.findByTestId("where")).toHaveTextContent("/objekte/property/einheiten/unit-2?eigentum=neu&eigentuemer=owner-one");
});

it("lists the units the person owns and leaves out corrected rows and other owners", async () => {
  asOwner([
    owned("a", "unit-1", { mea_share: "250.000000" }),
    owned("b", "unit-2", { valid_to: "2022-06-30", corrected_at: "2026-01-01T10:00:00Z" }),
    owned("c", "unit-2", { owner_profile_id: "someone-else" }),
    owned("d", "unit-rent", { valid_from: "2021-07-01", valid_to: "2023-12-31" }),
  ]);
  show();
  const card = await screen.findByRole("region", { name: "Eigentümer von Einheiten" });
  const rows = await within(card).findAllByRole("row");
  expect(rows.map(row => row.textContent)).toEqual([
    "EinheitVonBisMEA-Anteil",
    "Einheit 1 · Sonnenhof01.01.2020offen250",
    "Einheit 7 · Mietshaus01.07.202131.12.2023—",
  ]);
  expect(within(card).getByRole("link", { name: "Einheit 1 · Sonnenhof" })).toHaveAttribute("href", "/objekte/property/einheiten/unit-1");
  expect(within(card).queryByText(NOTHING_VISIBLE)).not.toBeInTheDocument();
});

it.each([
  ["without preparation rights", "CLERK", false],
  ["to a read-only role", "READ_ONLY", true],
])("shows the owned units but offers no assignment %s", async (_case, role, canPrepare) => {
  authRole.value = role; asOwner([owned("a", "unit-1")], canPrepare); show();
  const card = await screen.findByRole("region", { name: "Eigentümer von Einheiten" });
  expect(await within(card).findByRole("link", { name: "Einheit 1 · Sonnenhof" })).toBeVisible();
  expect(within(card).queryByRole("combobox")).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Eigentum zuordnen" })).not.toBeInTheDocument();
});

it("asks nothing about units from a person without an owner profile", async () => {
  profiles(); vi.spyOn(endpoints, "getPerson").mockResolvedValue({ ...person, can_prepare: true });
  const units = vi.spyOn(endpoints, "listUnits").mockResolvedValue([]);
  show(); await screen.findByRole("heading", { name: "Rollen / Profile" });
  expect(screen.queryByRole("region", { name: "Eigentümer von Einheiten" })).not.toBeInTheDocument();
  expect(units).not.toHaveBeenCalled();
});

it("reports in German that the units could not be loaded and keeps the rest of the page", async () => {
  asOwner(); vi.spyOn(endpoints, "listOwnership").mockRejectedValue(new Error("Synthetic outage")); show();
  const card = await screen.findByRole("region", { name: "Eigentümer von Einheiten" });
  expect(await within(card).findByRole("alert")).toHaveTextContent("Die Einheiten und das Eigentum konnten nicht geladen werden.");
  expect(within(card).queryByRole("combobox")).not.toBeInTheDocument();
  expect(screen.getByText("private@example.test")).toBeVisible();
});
