import { chooseOption } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { AccessCoveragePanel } from "./AccessCoveragePanel";

vi.mock("./AccessDispositionPanel",()=>({AccessDispositionPanel:()=>null}));
vi.mock("./AccessGrantProposalPanel",()=>({AccessGrantProposalPanel:()=>null}));

const snapshot = { id:"snapshot-1",generated_at:"2026-10-02T15:00:00Z",manifest_digest:"a".repeat(64),item_count:1,finding_count:1,review:null };
const item = { id:"property:property-1",kind:"property",resource_id:"property-1",references:{},findings:["DOMAIN_REQUIRED"],audience:[] };
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(()=>{cleanup();vi.restoreAllMocks();});
function setup() {
  vi.spyOn(api,"get").mockImplementation(async url=> url.includes("/items") ? {items:[item],next_cursor:null} : {items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
}

it("preserves the capture key after a lost response and shows concrete findings",async()=>{
  const post = vi.spyOn(api,"post").mockRejectedValueOnce(new Error("response lost")).mockResolvedValueOnce(snapshot);
  setup();
  fireEvent.click(screen.getByRole("button",{name:"Neuen Prüfstand erfassen"}));
  await screen.findByText(/Prüfstand nicht bestätigt/);
  fireEvent.click(screen.getByRole("button",{name:"Neuen Prüfstand erfassen"}));
  await screen.findByText("Ein ausdrücklicher Datenbereich fehlt.");
  expect(post.mock.calls[0][2]).toEqual(post.mock.calls[1][2]);
  expect(screen.getByRole("link",{name:"Datenbereich und Teamfreigaben prüfen"})).toHaveAttribute("href","/gebaeudedaten-rechte");
  expect(screen.queryByRole("button",{name:/aktivieren/i})).not.toBeInTheDocument();
});

it("requires acknowledgment and retries review with its original key",async()=>{
  const post = vi.spyOn(api,"post").mockRejectedValueOnce(new Error("response lost")).mockResolvedValueOnce({id:"review-1",reviewed_at:"2026-10-02T15:01:00Z",finding_count:1});
  setup();
  chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  await screen.findByText("Ein ausdrücklicher Datenbereich fehlt.");
  const button = screen.getByRole("button",{name:"Stand als geprüft vermerken"});
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByRole("checkbox"));fireEvent.click(button);
  await screen.findByText(/Prüfvermerk nicht bestätigt/);
  fireEvent.click(button);
  await waitFor(()=>expect(post).toHaveBeenCalledTimes(2));
  expect(post.mock.calls[0][2]).toEqual(post.mock.calls[1][2]);
});

it("reports stale evidence explicitly and supports failed history recovery",async()=>{
  vi.spyOn(api,"post").mockRejectedValue(new ApiError(409,"stale"));
  const get = vi.spyOn(api,"get").mockRejectedValueOnce(new Error("offline")).mockResolvedValue({items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  await screen.findByText(/Gespeicherte Prüfstände nicht verfügbar/);
  fireEvent.click(screen.getByRole("button",{name:"Gespeicherte Prüfstände laden"}));
  await screen.findByLabelText("Gespeicherten Stand auswählen");
  get.mockResolvedValue({items:[item],next_cursor:null});
  chooseOption(screen.getByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  await screen.findByText("Ein ausdrücklicher Datenbereich fehlt.");
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button",{name:"Stand als geprüft vermerken"}));
  await screen.findByText(/Der Prüfstand ist veraltet/);
});

it("distinguishes projected combined rights from existing grants and keeps activation unavailable",async()=>{
  vi.spyOn(api,"get").mockImplementation(async url=>url.includes("/items") ? {items:[{
    ...item,kind:"bank_account",findings:["COMBINED_READER_REQUIRED"],
    references:{strict_audience:[]},audience:[{grant_id:"grant-1",user_id:"team-1",effective_capabilities:["read"],capabilities:["read"]}],
  }],next_cursor:null} : {items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  await screen.findByText("Keine gemeinsam ausreichenden Berechtigungen.");
  expect(screen.getByText("Teamkennung team-1: Lesen")).toBeInTheDocument();
  expect(screen.getByText(/Kein Teammitglied kann diesen Eintrag/)).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/aktivieren/i})).not.toBeInTheDocument();
});

it("renders the saved combined audience in readable language",async()=>{
  vi.spyOn(api,"get").mockImplementation(async url=>url.includes("/items") ? {items:[{
    ...item,findings:[],references:{strict_audience:[{user_id:"team-2",capabilities:["prepare","read"]}]},
  }],next_cursor:null} : {items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  expect(await screen.findByText("Teamkennung team-2: Vorbereiten, Lesen")).toBeInTheDocument();
  expect(screen.getByText(/Diese Vorschau erteilt keine Freigaben/)).toBeInTheDocument();
});

it.each([
  ["/snapshots?", "Gespeicherte Prüfstände laden"],
  ["/items", "Einträge erneut laden"],
])("brings a failed reload of %s into view, not the failed first load", async (failing, label) => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(async url => {
      if (url.includes(failing)) return later(new Error("lost"));
      return { items: [snapshot], next_cursor: null };
    });
    render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
    if (failing === "/items") {
      chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
      // The list of the select scrolls to its active option; the refusal of the entries arrives in a later task.
      scroll.mockClear();
    }
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: label }));
      // The press itself does not move the page to the message it is about to replace.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});

it("names a right it does not know in German, never by its code", async () => {
  vi.spyOn(api,"get").mockImplementation(async url=>url.includes("/items") ? {items:[{
    ...item,references:{strict_audience:[{user_id:"team-2",capabilities:["archive"]}]},
    audience:[{grant_id:"grant-1",user_id:"team-1",effective_capabilities:["archive"],capabilities:["archive"]}],
  }],next_cursor:null} : {items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  expect(await screen.findByText("Teamkennung team-1: Unbekannt")).toBeVisible();
  expect(screen.getByText("Teamkennung team-2: Unbekannt")).toBeVisible();
});
