import { chooseOption } from "../test/select";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { AccessCoveragePanel } from "./AccessCoveragePanel";
import { AccessGrantProposalPanel } from "./AccessGrantProposalPanel";
import { AccessDispositionPanel } from "./AccessDispositionPanel";

vi.mock("./AccessDispositionPanel",()=>({AccessDispositionPanel:vi.fn(()=>null)}));
vi.mock("./AccessGrantProposalPanel",()=>({AccessGrantProposalPanel:vi.fn(()=>null)}));

const snapshot = { id:"snapshot-1",generated_at:"2026-10-02T15:00:00Z",manifest_digest:"a".repeat(64),item_count:1,finding_count:1,review:null };
const item = { id:"property:property-1",kind:"property",resource_id:"property-1",label:"Lindenweg 4",references:{},findings:["DOMAIN_REQUIRED"],audience:[] };
const users = [{ id:"team-1",email:"anna@example.test",display_name:"Anna Weber",is_active:true },{ id:"team-2",email:"ben@example.test",display_name:"",is_active:true }];
// A failed request answers in a later task than the press, as on a network.
const later = (reason: Error) => new Promise<never>((_, reject) => setTimeout(() => reject(reason), 5));
afterEach(()=>{cleanup();vi.restoreAllMocks();});
function setup() {
  vi.spyOn(api,"get").mockImplementation(async url=> url === "/api/users" ? users : url.includes("/items") ? {items:[item],next_cursor:null} : {items:[snapshot],next_cursor:null});
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
}
async function open(entries: object[], team: object[] | Error = users) {
  vi.spyOn(api,"get").mockImplementation(async url => {
    if (url === "/api/users") { if (team instanceof Error) throw team; return team; }
    return url.includes("/items") ? {items:entries,next_cursor:null} : {items:[snapshot],next_cursor:null};
  });
  render(<MemoryRouter><AccessCoveragePanel /></MemoryRouter>);
  chooseOption(await screen.findByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
}
const grant = (id: string, user_id: string, effective_capabilities: string[], revoked_at: string|null = null) =>
  ({ grant_id:id,user_id,capabilities:["read"],effective_capabilities,revoked_at });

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
  get.mockImplementation(async url => url === "/api/users" ? users : {items:[item],next_cursor:null});
  chooseOption(screen.getByLabelText("Gespeicherten Stand auswählen"), snapshot.id);
  await screen.findByText("Ein ausdrücklicher Datenbereich fehlt.");
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button",{name:"Stand als geprüft vermerken"}));
  await screen.findByText(/Der Prüfstand ist veraltet/);
});

it("distinguishes projected combined rights from existing grants and keeps activation unavailable",async()=>{
  await open([{ ...item,kind:"bank_account",findings:["COMBINED_READER_REQUIRED"],references:{strict_audience:[]},audience:[grant("grant-1","team-1",["read"])] }]);
  await screen.findByText("Keine gemeinsam ausreichenden Berechtigungen.");
  expect(await screen.findByText("Anna Weber: Lesen")).toBeInTheDocument();
  expect(screen.getByText(/Kein Teammitglied kann diesen Eintrag/)).toBeInTheDocument();
  expect(screen.queryByRole("button",{name:/aktivieren/i})).not.toBeInTheDocument();
});

it("renders the saved combined audience in readable language",async()=>{
  await open([{ ...item,findings:[],references:{strict_audience:[{user_id:"team-2",capabilities:["prepare","read"]}]} }]);
  expect(await screen.findByText("ben@example.test: Vorbereiten, Lesen")).toBeInTheDocument();
  expect(screen.getByText(/Diese Vorschau erteilt keine Freigaben/)).toBeInTheDocument();
});

it.each([
  ["/snapshots?", "Gespeicherte Prüfstände laden"],
  ["/items", "Einträge erneut laden"],
])("brings a failed reload of %s into view, not the failed first load", async (failing, label) => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockImplementation(async url => {
      if (url === "/api/users") return users;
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
  await open([{ ...item,references:{strict_audience:[{user_id:"team-2",capabilities:["archive"]}]},audience:[grant("grant-1","team-1",["archive"])] }]);
  expect(await screen.findByText("Anna Weber: Unbekannt")).toBeVisible();
  expect(screen.getByText("ben@example.test: Unbekannt")).toBeVisible();
});

it("says each record and member by name, one line per member, and shows no id", async () => {
  await open([
    { ...item,references:{ property_id:"property-1" },audience:[grant("grant-0","team-1",[],"2026-10-01T10:00:00Z"),grant("grant-1","team-1",["read","confirm"]),grant("grant-2","team-2",[],"2026-10-01T10:00:00Z")] },
    { id:"member:team-1",kind:"member",resource_id:"team-1",label:null,references:{},findings:[],audience:[] },
    { id:"knowledge_budget_policy:org-1",kind:"knowledge_budget_policy",resource_id:"org-1",label:null,references:{},findings:[],audience:[] },
  ]);
  expect(await screen.findByText("Anna Weber: Bestätigen, Lesen")).toBeVisible();
  expect(screen.getByText("Lindenweg 4")).toBeVisible();
  expect(screen.getByText("Anna Weber")).toBeVisible();
  expect(screen.getByText("ben@example.test: Freigabe widerrufen")).toBeVisible();
  expect(screen.getAllByText(/Anna Weber:/)).toHaveLength(1);
  const entries = screen.getByRole("region", { name: "Gespeicherter Prüfstand" }).querySelectorAll("article");
  for (const text of ["property-1", "team-1", "team-2", "org-1", "grant-1", "Kennung", "property_id"])
    for (const entry of entries) expect(entry).not.toHaveTextContent(text);
});

it("says that a record has no name it may show, and tells two members of one name apart", async () => {
  await open([{ ...item,id:"unit:u",kind:"unit",resource_id:"0f8a2c64-1111-4222-8333-444455556666",label:null,audience:[grant("grant-1","team-1",["read"])] }],
    [users[0],{ ...users[1],display_name:"Anna Weber" }]);
  expect(await screen.findByText("Bezeichnung nicht verfügbar")).toBeVisible();
  expect(screen.queryByText(/0f8a2c64/)).not.toBeInTheDocument();
  expect(screen.getByText("Anna Weber (anna@example.test): Lesen")).toBeVisible();
});

it("confirms nothing while the team's names could not be read", async () => {
  await open([{ ...item,audience:[grant("grant-1","team-1",["read"])] }], new Error("lost"));
  expect(await screen.findByText("Namen der Teammitglieder nicht verfügbar. Bitte die Einträge erneut laden.")).toBeVisible();
  expect(screen.getByText("Teammitglied nicht verfügbar: Lesen")).toBeVisible();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(screen.getByRole("button",{name:"Stand als geprüft vermerken"})).toBeDisabled();
  expect(vi.mocked(AccessGrantProposalPanel).mock.lastCall?.[0].complete).toBe(false);
  expect(vi.mocked(AccessDispositionPanel).mock.lastCall?.[0].complete).toBe(false);
  expect(vi.mocked(AccessDispositionPanel).mock.lastCall?.[0].memberLoaded("team-1")).toBe(false);
});

it("distinguishes a missing member from a loaded name in a successful users list", async () => {
  await open([{ ...item, audience: [grant("grant-1", "missing", ["read"])] }]);
  await screen.findByText("Teammitglied nicht verfügbar: Lesen");
  await waitFor(() => expect(vi.mocked(AccessGrantProposalPanel).mock.lastCall?.[0].complete).toBe(true));
  for (const panel of [AccessGrantProposalPanel, AccessDispositionPanel]) {
    const props = vi.mocked(panel).mock.lastCall![0];
    expect(props.memberLoaded("missing")).toBe(false);
    expect(props.memberLoaded("team-1")).toBe(true);
  }
});
