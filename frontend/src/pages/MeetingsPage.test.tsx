import { ConfirmProvider } from "../components/ui/confirm-dialog";
import { confirmInApp } from "../test/confirm";
import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { MeetingsPage } from "./MeetingsPage";
import { MeetingDetailPage } from "./MeetingDetailPage";

vi.mock("../auth/useAuth", () => ({ useAuth: () => ({ session: { user_id: "user", organization_id: "org", role: "CLERK" }, loading: false }) }));
vi.mock("../api/mail", () => ({ getMailDispatch: vi.fn().mockResolvedValue({ recipients: [], attempts: [] }), sendMailDispatch: vi.fn() }));

const json = (body: unknown) => new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
const meeting = { id: "meeting-1", property_id: "property-1", meeting_date: "2026-01-15", meeting_type: "ORDENTLICH", status: "PLANNED", location: "Testsaal", invitation_text: null, protocol_text: null };
const property = { id: "property-1", name: "T13 WEG", management_type: "WEG" };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it.each(["ORDENTLICH", "AUSSERORDENTLICH"])("creates a meeting with API type %s", async (type) => {
  const create = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/properties") return json([property]);
    if (init?.method === "POST") { create(JSON.parse(init.body as string)); return json(meeting); }
    return json([]);
  }));
  render(<ConfirmProvider><MemoryRouter><MeetingsPage /></MemoryRouter></ConfirmProvider>);
  await screen.findByRole("option", { hidden: true, name: "T13 WEG" });
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Versammlung" }));
  chooseOption(screen.getByLabelText(/WEG-Objekt/), "property-1");
  fireEvent.change(screen.getByLabelText(/Datum/), { target: { value: "2026-01-15" } });
  if (type === "AUSSERORDENTLICH") chooseOption(screen.getByLabelText(/Typ/), type);
  fireEvent.click(screen.getByRole("button", { name: "Versammlung anlegen" }));
  await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ meeting_type: type })));
});

it("filters API meeting statuses and renders their labels", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(url === "/api/properties" ? [property] : [meeting, { ...meeting, id: "held-1", status: "HELD", location: "Erledigt" }])));
  render(<ConfirmProvider><MemoryRouter initialEntries={["/?status=PLANNED"]}><MeetingsPage /></MemoryRouter></ConfirmProvider>);
  expect(await screen.findByText("Testsaal")).toBeInTheDocument();
  expect(screen.queryByText("Erledigt")).not.toBeInTheDocument();
  expect(screen.getByText("Geplant", { selector: "td span" })).toBeInTheDocument();
  expect(screen.getByText("Ordentlich", { selector: "td" })).toBeInTheDocument();
});

it.each(["ANGENOMMEN", "ABGELEHNT"])("creates a TOP resolution with API result %s and transfers after HELD", async (result) => {
  const create = vi.fn(); const transfer = vi.fn();
  let current = { ...meeting }; const resolutions: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/properties") return json([property]);
    if (url.endsWith("/agenda")) return json([{ id: "top-1", meeting_id: meeting.id, item_number: 1, title: "Jahresabrechnung 2025" }]);
    if (url.endsWith("/hold")) { current = { ...current, status: "HELD" }; return json(current); }
    if (url.endsWith("/register") && init?.method === "POST") { transfer(); return json({ id: "entry-1" }); }
    if (url.includes("/resolutions")) {
      if (init?.method === "POST") { const body = JSON.parse(init.body as string); create(body); resolutions.push({ ...body, id: "resolution-1" }); return json(resolutions[0]); }
      return json(resolutions);
    }
    return json(current);
  }));
  render(<ConfirmProvider><MemoryRouter initialEntries={["/versammlungen/meeting-1"]}><Routes><Route path="/versammlungen/:meetingId" element={<MeetingDetailPage />} /></Routes></MemoryRouter></ConfirmProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "+ Beschluss" }));
  fireEvent.change(screen.getByLabelText(/Beschlusswortlaut/), { target: { value: "T13 Abrechnung beschlossen" } });
  fireEvent.change(screen.getByLabelText(/Stimmen Ja/), { target: { value: "2" } });
  if (result === "ABGELEHNT") chooseOption(screen.getByLabelText(/Ergebnis/), result);
  fireEvent.click(screen.getByRole("button", { name: "Beschluss erfassen" }));
  await waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ result, agenda_item_id: "top-1", votes_yes: 2 })));
  await screen.findByText(result === "ANGENOMMEN" ? "Angenommen" : "Abgelehnt", { selector: "span" });
  fireEvent.click(screen.getByRole("button", { name: "Als durchgeführt markieren" }));
  await confirmInApp("Als durchgeführt markieren");
  fireEvent.click(await screen.findByRole("button", { name: "In Beschluss-Sammlung" }));
  await waitFor(() => expect(transfer).toHaveBeenCalledOnce());
  expect(await screen.findByRole("button", { name: "Übernommen" })).toBeDisabled();
  expect(screen.queryByRole("button", { name: "+ TOP hinzufügen" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Beschluss" })).not.toBeInTheDocument();
});

it("says in German that the server could not be reached on the meeting list", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  render(<ConfirmProvider><MemoryRouter><MeetingsPage /></MemoryRouter></ConfirmProvider>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
  expect(screen.queryByText(/Failed to fetch/)).toBeNull();
});

it("asks for the property without dashes, breaks long names and places and names unknown codes in German", async () => {
  const long = "M".repeat(60);
  vi.stubGlobal("fetch", vi.fn(async (url: string) => json(url === "/api/properties" ? [{ ...property, name: long }]
    : [{ ...meeting, location: long, meeting_type: "VIRTUAL", status: "CANCELLED" }])));
  const view = render(<ConfirmProvider><MemoryRouter><MeetingsPage /></MemoryRouter></ConfirmProvider>);
  await screen.findByRole("link", { name: "Details" });
  const cells = view.container.querySelectorAll("tbody td");
  for (const cell of [cells[1], cells[3]]) expect(cell.querySelector(".breakable-token")).toHaveTextContent(long);
  expect(view.container.querySelector(".cell-name")).toBeNull();
  expect(cells[2]).toHaveTextContent("Unbekannter Typ");
  expect(cells[4]).toHaveTextContent("Unbekannter Status");
  fireEvent.click(screen.getByRole("button", { name: "+ Neue Versammlung" }));
  expect(nativeSelect(screen.getByLabelText(/WEG-Objekt/)).options[0].text).toBe("Objekt wählen");
});
