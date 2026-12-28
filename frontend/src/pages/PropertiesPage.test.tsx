import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { PropertiesPage } from "./PropertiesPage";
import { ApiError, api } from "../api/client";
import { withRefusalView } from "../test/refusalView";

withRefusalView();

const auth = vi.hoisted(() => ({ role: "OWNER_ADMIN", user_id: "publisher" }));
vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: auth }) }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); auth.role = "OWNER_ADMIN"; });

it("requires explicit audience choice and retains creation payload/key after a lost response", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  const post = vi.spyOn(api, "post").mockRejectedValueOnce(new Error("Reply lost")).mockResolvedValue({ id: "created" });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  const audience = screen.getByRole("checkbox", { name: /Datenbereich anlegen/ });
  expect(audience).not.toBeChecked();
  fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Reviewed house" } });
  fireEvent.click(audience);
  fireEvent.change(screen.getByLabelText("Begründung der Freigabe *"), { target: { value: "Responsible for this building" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await screen.findByText("Reply lost");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument());
  expect(post.mock.calls).toHaveLength(2);
  expect(post.mock.calls[0][1]).toEqual(post.mock.calls[1][1]);
  expect(post.mock.calls[0][2]?.headers).toEqual(post.mock.calls[1][2]?.headers);
  expect(new Headers(post.mock.calls[0][2]?.headers).get("Idempotency-Key")).toBeTruthy();
  expect(post.mock.calls[0][1]).toMatchObject({ data_audience: {
    label: "Reviewed house", reason: "Responsible for this building", grants: [{
      user_id: "publisher", capabilities: ["read", "prepare", "approve", "export"], reason: "Responsible for this building",
    }],
  } });
});

it("does not offer administrative self-grants to a clerk", async () => {
  auth.role = "CLERK";
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  expect(screen.queryByRole("checkbox", { name: /Datenbereich anlegen/ })).not.toBeInTheDocument();
});

it("explicitly labels the management select without including its option text", async () => {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path.startsWith("/api/properties/page")) return { items: [], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  await screen.findByText("Keine Objekte vorhanden.");
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  const select = screen.getByRole("combobox", { name: "Verwaltungsart *" });
  expect(select).toHaveAttribute("aria-label", "Verwaltungsart *");
  expect(select).toHaveAccessibleName("Verwaltungsart *");
  expect(select).toHaveTextContent("Mietobjekt");
  chooseOption(select, "WEG");
  expect(nativeSelect(select)).toHaveValue("WEG");
});

it("names the settlement start and shows the inclusive month pattern", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  const month = screen.getByRole("combobox", { name: "Beginn des Abrechnungszeitraums" });
  chooseOption(month, "4");
  expect(screen.getByText("1. April bis 31. März")).toBeVisible();
});

it("saves the property state and allows the nationwide fallback", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  const post = vi.spyOn(api, "post").mockResolvedValue({ id: "created" });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  const state = screen.getByRole("combobox", { name: "Bundesland" });
  expect(nativeSelect(state)).toHaveValue("");
  chooseOption(state, "BY");
  fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Bayerisches Mietobjekt" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(post).toHaveBeenCalled());
  expect(post.mock.calls[0][1]).toMatchObject({ federal_state: "BY" });
});

it("shows the refusal of the PLZ at the field and keeps the other entries", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  const message = "PLZ ungültig: Eine Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115.";
  const post = vi.spyOn(api, "post")
    .mockRejectedValueOnce(new ApiError(422, message, "property_zip_code_invalid", undefined, { code: "property_zip_code_invalid", field: "zip_code", message }))
    .mockResolvedValue({ id: "created" });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Sonnenweg 5" } });
  fireEvent.change(screen.getByLabelText("Stadt"), { target: { value: "Teststadt" } });
  const zip = screen.getByLabelText("PLZ");
  fireEvent.change(zip, { target: { value: "abc" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(message);
  expect(zip).toHaveAccessibleDescription(message);
  expect(zip).toHaveAttribute("aria-invalid", "true");
  expect(zip).toHaveValue("abc");
  expect(screen.getByLabelText("Name *")).toHaveValue("Sonnenweg 5");
  expect(screen.getByLabelText("Stadt")).toHaveValue("Teststadt");
  expect(screen.getByRole("heading", { name: "Neues Objekt anlegen" })).toBeInTheDocument();
  // The refusal belongs to the field: it is not repeated above the form.
  expect(screen.getAllByText(message)).toHaveLength(1);
  fireEvent.change(zip, { target: { value: "10115" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(zip).toHaveAttribute("aria-invalid", "false");
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Speichern" })).not.toBeInTheDocument());
  expect(post.mock.calls[1][1]).toMatchObject({ name: "Sonnenweg 5", zip_code: "10115", city: "Teststadt" });
});

it("keeps another refusal of the save above the form, not at the PLZ", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ items: [], next_cursor: null });
  vi.spyOn(api, "post").mockRejectedValue(new ApiError(409, "Ein Eintrag mit diesen Angaben existiert bereits.", "database_duplicate", undefined, { code: "database_duplicate", message: "Ein Eintrag mit diesen Angaben existiert bereits." }));
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Sonnenweg 5" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByText("Ein Eintrag mit diesen Angaben existiert bereits.")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Ein Eintrag mit diesen Angaben existiert bereits.");
  expect(screen.getByLabelText("PLZ")).toHaveAttribute("aria-invalid", "false");
});

const PROPERTY = { id: "p1", name: "Sonnenweg 5", management_type: "MIET", street: "Sonnenweg 5", zip_code: "10115", city: "Berlin", fiscal_year_start_month: 1 };
const READ_ONLY_REASON = "Ihre Organisation ist während der siebentägigen Widerrufsfrist schreibgeschützt.";

function mockLifecycle(deletion: { status: string; execute_after: string | null } | null) {
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/organizations/me") return { id: "org", name: "Verwaltung", import_available: false, deletion } as never;
    if (path.startsWith("/api/properties/page")) return { items: [PROPERTY], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
}

it.each(["OWNER_ADMIN", "CLERK"])("disables every change on the Objekte list for %s during the cooling-off period and says why", async role => {
  auth.role = role;
  mockLifecycle({ status: "cooling_off", execute_after: "2026-12-17T12:00:00Z" });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  await screen.findAllByText("Sonnenweg 5");
  const reason = await screen.findByText(READ_ONLY_REASON);
  for (const name of ["CSV-Stammdaten importieren", "Teilungserklärung importieren", "+ Neues Objekt"]) {
    const button = screen.getByRole("button", { name });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription(READ_ONLY_REASON);
  }
  expect(screen.queryByRole("link", { name: "Teilungserklärung importieren" })).not.toBeInTheDocument();
  const edits = screen.getAllByRole("button", { name: "Bearbeiten" });
  expect(edits.length).toBeGreaterThan(0);
  for (const edit of edits) expect(edit).toBeDisabled();
  expect(reason).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  expect(screen.queryByRole("heading", { name: "Neues Objekt anlegen" })).not.toBeInTheDocument();
});

it("keeps the Objekte controls active and shows no reason outside the cooling-off period", async () => {
  mockLifecycle(null);
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  await screen.findAllByText("Sonnenweg 5");
  await waitFor(() => expect(api.get).toHaveBeenCalledWith("/api/organizations/me"));
  expect(screen.queryByText(READ_ONLY_REASON)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "+ Neues Objekt" })).toBeEnabled();
  expect(screen.getByRole("link", { name: "Teilungserklärung importieren" })).toBeVisible();
  for (const edit of screen.getAllByRole("button", { name: "Bearbeiten" })) expect(edit).toBeEnabled();
});

it("lets a name and an address without a space break after any character inside their cells", async () => {
  const name = "O".repeat(95);
  vi.spyOn(api, "get").mockImplementation(async path => {
    if (path === "/api/organizations/me") return { id: "org", name: "Verwaltung", import_available: false, deletion: null } as never;
    if (path.startsWith("/api/properties/page")) return { items: [{ ...PROPERTY, name, street: "S".repeat(60) }], next_cursor: null } as never;
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  const link = await screen.findByRole("link", { name });
  expect(link.parentElement?.localName).toBe("td");
  expect(link.querySelector(".breakable-token")).toHaveTextContent(name);
  expect(screen.getByRole("cell", { name: /^S+, 10115 Berlin$/ }).querySelector(".breakable-token")).toHaveTextContent("S".repeat(60));
});

const house = { id: "house", name: "Musterhaus", street: "Ringstraße 4", zip_code: "10115", city: "Berlin", management_type: "MIET", fiscal_year_start_month: 1 };
function showList(items: unknown[] = [house]) {
  vi.spyOn(api, "get").mockResolvedValue({ items, next_cursor: null });
  return render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
}

it("writes the address with no comma between the postal code and the city", async () => {
  showList([house, { ...house, id: "bare", name: "Ohne Straße", street: "", zip_code: "20095", city: "Hamburg" }]);
  expect(await screen.findByRole("cell", { name: "Ringstraße 4, 10115 Berlin" })).toBeVisible();
  expect(screen.getByRole("cell", { name: "20095 Hamburg" })).toBeVisible();
  expect(document.querySelector(".paged-table")).toBeNull();
});

it("marks the reason of the data release as required and hangs its checkbox into the card", async () => {
  showList([]);
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  const audience = screen.getByRole("checkbox", { name: /Datenbereich anlegen/ });
  expect(audience.closest("label")).toHaveClass("choice-hang");
  fireEvent.click(audience);
  expect(screen.getByLabelText("Begründung der Freigabe *")).toBeRequired();
});

it("keeps what was typed when the button of the open form is pressed again, and returns the focus to it", async () => {
  showList();
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  const add = screen.getByRole("button", { name: "+ Neues Objekt" });
  for (const opener of [edit, add]) {
    fireEvent.click(opener);
    fireEvent.change(screen.getByLabelText("Straße"), { target: { value: "Neue Gasse 1" } });
    fireEvent.click(opener);
    expect(screen.getByLabelText("Straße")).toHaveValue("Neue Gasse 1");
    expect(screen.getByLabelText("Name *")).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: "Abbrechen" }));
    expect(opener).toHaveFocus();
  }
});

it("returns the focus to the row's button after the property is saved", async () => {
  // The refresh is answered by hand, so that the page is rendered while it is on its way, and it renames the property.
  let saved = false;
  let answer: (() => void) | undefined;
  vi.spyOn(api, "get").mockImplementation(async path => {
    const refresh = saved && path.startsWith("/api/properties/page");
    if (refresh) await new Promise<void>(resolve => { answer = resolve; });
    return { items: [refresh ? { ...house, name: "Neues Haus" } : house], next_cursor: null } as never;
  });
  vi.spyOn(api, "put").mockImplementation(async () => { saved = true; return house as never; });
  render(<MemoryRouter><PropertiesPage /></MemoryRouter>);
  const edit = await screen.findByRole("button", { name: "Bearbeiten" });
  fireEvent.click(edit);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(answer).toBeDefined());
  await act(async () => answer!());
  await screen.findByRole("link", { name: "Neues Haus" });
  expect(edit).toBeInTheDocument();
  expect(edit).toHaveFocus();
});

it("says that the server cannot be reached when a property cannot be saved", async () => {
  showList([]);
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  fireEvent.click(screen.getByRole("button", { name: "+ Neues Objekt" }));
  fireEvent.change(screen.getByLabelText("Name *"), { target: { value: "Haus" } });
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});

/** jsdom has no `scrollIntoView`: the calls are recorded, each with the element it scrolled. */
function watchScrolls() {
  const scroll = vi.fn();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, writable: true, value: scroll });
  return scroll;
}
afterEach(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });

it("states a refused property save in the form above its buttons and brings it into view", async () => {
  const scroll = watchScrolls();
  showList();
  vi.spyOn(api, "put").mockRejectedValue(new ApiError(409, "Ein Objekt mit diesem Namen besteht bereits."));
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  const save = screen.getByRole("button", { name: "Speichern" });
  fireEvent.click(save);
  const alert = await screen.findByRole("alert");
  expect(save.closest("form")).toContainElement(alert);
  expect(alert.compareDocumentPosition(save) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
});

it("brings a refusal back into view when the same save is refused again with the same words", async () => {
  const scroll = watchScrolls();
  showList();
  fireEvent.click(await screen.findByRole("button", { name: "Bearbeiten" }));
  fireEvent.change(screen.getByLabelText("Gesamtfläche (m²)"), { target: { value: "abc" } });
  const save = screen.getByRole("button", { name: "Speichern" });
  fireEvent.click(save);
  const alert = await screen.findByRole("alert");
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
  scroll.mockClear();
  fireEvent.click(save);
  await waitFor(() => expect(scroll.mock.contexts).toContain(alert));
});
