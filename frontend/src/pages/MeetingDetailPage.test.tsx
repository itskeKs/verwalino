import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { MeetingDetailPage } from "./MeetingDetailPage";
import { AuthCtx } from "../auth/useAuth";

const meeting = { id: "meeting-1", property_id: "property-1", meeting_date: "2026-11-15", meeting_type: "ORDENTLICH", status: "PLANNED", location: "Saal", invitation_text: "Willkommen", protocol_text: null };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
function mount(role = "OWNER_ADMIN") {
  render(<ConfirmProvider><AuthCtx.Provider value={{ loading: false, session: { user_id: "user-1", organization_id: "org-1", role }, login: vi.fn(), completeSecondFactor: vi.fn(), reloadSession: vi.fn(), logout: vi.fn() }}><MemoryRouter initialEntries={["/versammlungen/meeting-1"]}><Routes><Route path="/versammlungen/:meetingId" element={<MeetingDetailPage />} /></Routes></MemoryRouter></AuthCtx.Provider></ConfirmProvider>);
}
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each(["OWNER_ADMIN", "CLERK", "READ_ONLY"])("opens the actual invitation PDF URL in a new tab for %s", async (role) => {
  const open = vi.spyOn(window, "open").mockReturnValue(null);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda") || url.endsWith("/resolutions")) return json([]);
    return json(meeting);
  }));
  mount(role);
  fireEvent.click(await screen.findByRole("button", { name: "Einladung als PDF" }));
  expect(open).toHaveBeenCalledWith("/api/meetings/meeting-1/invitation.pdf", "_blank", "noopener,noreferrer");
});

it("does not offer invitation export while loading", () => {
  vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
  mount();
  expect(screen.queryByRole("button", { name: "Einladung als PDF" })).not.toBeInTheDocument();
});

it("does not offer invitation export after a denied meeting load", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Versammlungsdaten nicht gefunden oder nicht zugänglich." }, 404)));
  mount();
  expect(await screen.findByText(/Versammlungsdaten nicht gefunden oder nicht zugänglich\./)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Einladung als PDF" })).not.toBeInTheDocument();
});

it.each([true, false])("uses backend short-notice metadata (%s), not browser date arithmetic", async (shortNotice) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties" || url.endsWith("/agenda") || url.endsWith("/resolutions")) return json([]);
    return json({ ...meeting, meeting_date: "2000-01-01", invitation_short_notice: shortNotice });
  }));
  mount();
  await screen.findByRole("button", { name: "Einladung als PDF" });
  if (shortNotice) expect(screen.getByText(/Weniger als drei Wochen/)).toBeInTheDocument();
  else expect(screen.queryByText(/Weniger als drei Wochen/)).not.toBeInTheDocument();
});

it("shows the missing owner address as a note instead of a failed Versandhistorie", async () => {
  const blocker = { code: "owner_address_missing", owners: [{ person_id: "person-1", name: "Anna Berg" }] };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda") || url.endsWith("/resolutions")) return json([]);
    if (url === "/api/mail/invitation/meeting-1") return json({ recipients: [{ person_id: "person-1", name: "Anna Berg", email: null }], attempts: [], blocker });
    return json(meeting);
  }));
  mount();
  const note = (await screen.findByText(/Für die Einladung fehlt die Postanschrift von/)).closest("[role=note]") as HTMLElement;
  expect(within(note).getByRole("link", { name: "Anna Berg" })).toHaveAttribute("href", "/personen/person-1");
  expect(screen.queryByText(/Versandhistorie konnte nicht geladen werden|HTTP 422/)).not.toBeInTheDocument();
  expect(screen.queryByLabelText("E-Mail-Empfänger")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Einladung als PDF" })).toBeEnabled();
});

const top = (n: number) => ({ id: `top-${n}`, organization_id: "org-1", meeting_id: "meeting-1", item_number: n, title: `TOP ${n}`, description: null });
const resolution = (n: number) => ({ id: `res-${n}`, organization_id: "org-1", meeting_id: "meeting-1", agenda_item_id: null, wording: `Beschluss ${n}`, votes_yes: 1, votes_no: 0, votes_abstain: 0, votes_yes_mea: null, votes_no_mea: null, votes_abstain_mea: null, result: "ANGENOMMEN", majority_type: null });
function stubMeeting(tops: number, resolutions: number, onDelete?: () => Response) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "DELETE" && onDelete) return onDelete();
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda")) return json(Array.from({ length: tops }, (_, i) => top(i + 1)));
    if (url.endsWith("/resolutions")) return json(Array.from({ length: resolutions }, (_, i) => resolution(i + 1)));
    return json(meeting);
  }));
}
it.each([
  [1, 0, "TOP löschen?", "Beschlüsse zu diesem TOP bleiben erhalten und stehen danach unter „Beschluss (ohne TOP)“."],
  [0, 1, "Beschluss löschen?", "Der Beschluss wird endgültig gelöscht. Ein Beschluss, der schon in der Beschluss-Sammlung steht, kann nicht gelöscht werden."],
] as const)("asks before deleting meeting content (%i TOPs, %i resolutions) and says what follows", async (tops, resolutions, question, consequence) => {
  const remove = vi.fn(() => new Response(null, { status: 204 }));
  stubMeeting(tops, resolutions, remove);
  mount();
  const action = await screen.findByRole("button", { name: "Löschen" });
  fireEvent.click(action);
  expect(screen.getByRole("dialog")).toHaveAccessibleName(question);
  expect(screen.getByRole("dialog")).toHaveAccessibleDescription(consequence);
  await confirmInApp("Abbrechen");
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(action);
  await confirmInApp("Löschen bestätigen");
  expect(remove).toHaveBeenCalledTimes(1);
});

const ASK = "Versammlung löschen? Nur geplante Versammlungen können gelöscht werden.";

it.each([
  [0, 0, ASK],
  [1, 0, `${ASK} 1 TOP dieser Versammlung wird mit gelöscht.`],
  [3, 0, `${ASK} 3 TOPs dieser Versammlung werden mit gelöscht.`],
  [0, 1, `${ASK} 1 Beschluss dieser Versammlung wird mit gelöscht.`],
  [1, 2, `${ASK} 1 TOP und 2 Beschlüsse dieser Versammlung werden mit gelöscht.`],
  [2, 1, `${ASK} 2 TOPs und 1 Beschluss dieser Versammlung werden mit gelöscht.`],
])("names what goes with the meeting when asking to delete it (%i TOPs, %i Beschlüsse)", async (tops, resolutions, expected) => {
  stubMeeting(tops, resolutions);
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "Versammlung löschen" }));
  expect(screen.getByRole("dialog")).toHaveAccessibleName("Versammlung löschen?");
  expect(screen.getByRole("dialog")).toHaveAccessibleDescription(expected.replace("Versammlung löschen? ", ""));
  await confirmInApp("Abbrechen");
});

it("says in German why the meeting stays when the Beschluss-Sammlung holds one of its resolutions", async () => {
  const message = "Die Versammlung kann nicht gelöscht werden: Ein Beschluss steht bereits in der Beschluss-Sammlung. Eingetragene Beschlüsse sind unveränderlich.";
  stubMeeting(1, 1, () => json({ detail: { code: "meeting_has_registered_resolution", message } }, 409));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "Versammlung löschen" }));
  await confirmInApp("Löschen bestätigen");
  expect(await screen.findByText(message)).toBeInTheDocument();
  expect(screen.queryByText(/Durchgeführte Versammlungen können nicht gelöscht werden/)).not.toBeInTheDocument();
});

it("shows the API's own reason for a held meeting instead of a text of its own", async () => {
  stubMeeting(0, 0, () => json({ detail: { code: "meeting_held", message: "Durchgeführte Versammlungen können nicht gelöscht werden." } }, 409));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "Versammlung löschen" }));
  await confirmInApp("Löschen bestätigen");
  expect(await screen.findByText("Durchgeführte Versammlungen können nicht gelöscht werden.")).toBeInTheDocument();
});

it("shows the MEA votes of a resolution in German notation", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda")) return json([]);
    if (url.endsWith("/resolutions")) return json([{ ...resolution(1), votes_yes_mea: "600.000000", votes_no_mea: "1000.500000", votes_abstain_mea: "0.000000" }]);
    return json(meeting);
  }));
  mount();
  const line = await screen.findByText(/MEA Ja:/);
  expect(line.closest("div")).toHaveTextContent("MEA Ja: 600 | MEA Nein: 1.000,5 | MEA Enthaltung: 0");
});

it.each([
  ["Begrüßung", "TOP 1: Begrüßung"],
  ["Verwaltungsbeiratsentlastungsbeschlussfassungsvorbereitungsunterlagen", "TOP 1: Verwaltungsbeiratsentlastungsbeschlussfassungsvorbereitungsunterlagen"],
])("writes „TOP n:“ and the title %j as one inline heading that wraps inside the card", async (title, heading) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda")) return json([{ ...top(1), title, description: "Beschreibung" }]);
    if (url.endsWith("/resolutions")) return json([]);
    return json(meeting);
  }));
  mount();
  const number = await screen.findByText("TOP 1:");
  // The title is a text of the same element as its number, not a second item of the grid that holds the description.
  expect(number.parentElement).toHaveTextContent(heading);
  expect(number.parentElement).not.toHaveClass("grid");
  expect(number.parentElement).toHaveClass("min-w-0");
  expect(number.parentElement!.parentElement).toHaveClass("grid");
  expect(number.parentElement!.parentElement!.children[1]).toHaveTextContent("Beschreibung");
});

it("puts the MEA toggle of the resolution form in a group of its own, so the buttons of the card fill the row together on a phone", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties") return json([{ id: "property-1", name: "WEG" }]);
    if (url.endsWith("/agenda") || url.endsWith("/resolutions")) return json([]);
    return json(meeting);
  }));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "+ Beschluss (ohne TOP)" }));
  const toggle = await screen.findByRole("button", { name: "MEA-Stimmen anzeigen (optional)" });
  expect(toggle.parentElement).toHaveClass("actions");
});

const answers = (overrides: { meeting?: object; property?: string; agenda?: object[]; resolutions?: object[] } = {}, write?: (url: string, init: RequestInit) => Response | Promise<Response>) =>
  vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method && init.method !== "GET") return write!(url, init);
    if (url === "/api/properties") return json([{ id: "property-1", name: overrides.property ?? "WEG" }]);
    if (url.endsWith("/agenda")) return json(overrides.agenda ?? []);
    if (url.endsWith("/resolutions")) return json(overrides.resolutions ?? []);
    if (url.startsWith("/api/mail/")) return json({ recipients: [], attempts: [] });
    return json({ ...meeting, ...overrides.meeting });
  });

it("keeps the title and the way back around a lost read and names the unreachable server", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  mount();
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
  expect(screen.getByRole("heading", { level: 1, name: "Versammlung" })).toBeVisible();
  expect(screen.getByRole("link", { name: "← Alle Versammlungen" })).toHaveAttribute("href", "/versammlungen");
  expect(screen.getByRole("button", { name: "Erneut laden" })).toBeEnabled();
});

it("says in German that a save could not reach the server", async () => {
  vi.stubGlobal("fetch", answers({}, () => Promise.reject(new TypeError("Failed to fetch"))));
  mount();
  fireEvent.click((await screen.findAllByRole("button", { name: "Bearbeiten" }))[0]);
  fireEvent.click(screen.getByRole("button", { name: "Speichern" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Der Server ist nicht erreichbar.");
  expect(alert).not.toHaveTextContent("Failed to fetch");
});

it("reads MEA votes with a decimal comma and refuses a number with an ambiguous dot", async () => {
  const sent: Record<string, unknown>[] = [];
  vi.stubGlobal("fetch", answers({}, (_url, init) => { sent.push(JSON.parse(init.body as string)); return json(resolution(1)); }));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "+ Beschluss (ohne TOP)" }));
  fireEvent.click(screen.getByRole("button", { name: "MEA-Stimmen anzeigen (optional)" }));
  expect(["MEA Ja", "MEA Nein", "MEA Enthaltung"].map(name => screen.getByLabelText(name).getAttribute("placeholder"))).toEqual(["z. B. 520", "z. B. 180", "z. B. 300"]);
  fireEvent.change(screen.getByLabelText(/Beschlusswortlaut/), { target: { value: "Dach" } });
  fireEvent.change(screen.getByLabelText("MEA Ja"), { target: { value: "520,5" } });
  fireEvent.change(screen.getByLabelText("MEA Nein"), { target: { value: "1.234" } });
  fireEvent.click(screen.getByRole("button", { name: "Beschluss erfassen" }));
  expect(screen.getByRole("alert")).toHaveTextContent("MEA Nein: Bitte eine nichtnegative Zahl wie 1.234,5 mit Dezimalkomma und höchstens sechs Nachkommastellen eingeben.");
  expect(screen.getByLabelText("MEA Nein")).toHaveAttribute("aria-invalid", "true");
  // The refusal stands directly under its field, which carries the red border.
  expect(screen.getByLabelText("MEA Nein").closest("div")).toContainElement(screen.getByRole("alert"));
  expect(screen.getByLabelText("MEA Ja").closest("div")).not.toContainElement(screen.getByRole("alert"));
  expect(screen.getByLabelText("MEA Nein")).toHaveAttribute("data-refusal");
  expect(screen.getByLabelText("MEA Nein")).toHaveFocus();
  // Also from a submit button that has the focus, and when the refusal has to show the hidden fields first.
  fireEvent.click(screen.getByRole("button", { name: "MEA-Stimmen ausblenden" }));
  screen.getByRole("button", { name: "Beschluss erfassen" }).focus();
  fireEvent.click(screen.getByRole("button", { name: "Beschluss erfassen" }));
  expect(screen.getByLabelText("MEA Nein")).toHaveFocus();
  expect(sent).toEqual([]);
  fireEvent.change(screen.getByLabelText("MEA Nein"), { target: { value: "1.234,0" } });
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Beschluss erfassen" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ votes_yes_mea: "520.5", votes_no_mea: "1234.0", votes_abstain_mea: null });
});

it("breaks long free text without spelling out ordinary words and names unknown codes in German", async () => {
  const long = "L".repeat(60);
  vi.stubGlobal("fetch", answers({
    property: long, meeting: { location: long, invitation_text: long, protocol_text: long, status: "CANCELLED", meeting_type: "VIRTUAL" },
    agenda: [{ id: "top-1", meeting_id: "meeting-1", item_number: 1, title: long, description: long }],
    resolutions: [{ ...resolution(1), agenda_item_id: "top-1", wording: long, majority_type: long, result: "VERTAGT" }, { ...resolution(2), wording: long }],
  }));
  mount();
  await screen.findByText("Übersicht");
  expect(document.querySelectorAll(".breakable-token")).toHaveLength(9);
  expect(document.querySelector(".break-words")).toBeNull();
  expect(screen.getAllByText("Unbekannter Status")).toHaveLength(2);
  expect(screen.getByText("Unbekannter Typ")).toBeVisible();
  expect(screen.getByText("Unbekanntes Ergebnis")).toBeVisible();
});

it("offers a resolution outside the agenda as „Ohne TOP“", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url === "/api/properties" || url.endsWith("/agenda") || url.endsWith("/resolutions")) return json([]);
    return json(meeting);
  }));
  mount();
  fireEvent.click(await screen.findByRole("button", { name: "+ Beschluss (ohne TOP)" }));
  expect(nativeSelect(screen.getByRole("combobox", { name: /TOP/ })).options[0].text).toBe("Ohne TOP");
});
