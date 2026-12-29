import { typeDate } from "../test/date";
import { chooseOption } from "../test/select";
import { afterEach,expect,it,vi } from "vitest";
import { cleanup,fireEvent,render,screen,waitFor } from "@testing-library/react";
import { api,ApiError } from "../api/client";
import { AccessGrantProposalPanel } from "./AccessGrantProposalPanel";

const items=[{id:"scope:s",kind:"accounting_scope",resource_id:"s",label:"WEG-Kreis · Lindenweg 4",references:{},audience:[{grant_id:"old",user_id:"u",capabilities:["read","prepare"],revoked_at:null}]},
  {id:"member:u",kind:"member",resource_id:"u",references:{role:"CLERK",active:true},audience:[]}];
const change={domain_kind:"financial",audience_id:"s",user_id:"u",expected_grant_id:"old",capabilities:["read","export"],expires_at:null};
const proposal={id:"p",proposal_digest:"b".repeat(64),changes:[change],acceptance:null};
afterEach(()=>{cleanup();vi.restoreAllMocks();});
function panel(complete=true,reviewed=true){return <AccessGrantProposalPanel snapshotId="s1" digest={"a".repeat(64)} items={items} complete={complete} reviewed={reviewed} memberName={()=>"Anna Weber"} memberLoaded={()=>true} />;}

it("rejects a partial expiry instead of proposing an unlimited grant", async () => {
  vi.spyOn(api, "get").mockResolvedValue(null);
  render(panel());
  chooseOption(await screen.findByLabelText("Datenbereich"), "scope:s");
  chooseOption(screen.getByLabelText("Teammitglied"), "u");
  typeDate(screen.getByLabelText("Ablaufdatum (optional)"), "05.03.2099");
  const add = screen.getByRole("button", { name: "Änderung vormerken" });
  fireEvent.click(add);
  expect(screen.queryByText("Ohne Ablaufdatum")).not.toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Bitte geben Sie eine Uhrzeit im Format HH:MM ein.");
  typeDate(screen.getByLabelText("Uhrzeit"), "14:05");
  fireEvent.click(add);
  expect(screen.getByText(/Gültig bis 05.03.2099/)).toBeVisible();
});

it("names the role of a team member in German", async () => {
  vi.spyOn(api, "get").mockResolvedValue(null);
  render(panel());
  const member = await screen.findByLabelText("Teammitglied");
  chooseOption(member, "u");
  expect(member).toHaveTextContent("Anna Weber · Sachbearbeiter:in");
});

it("says a saved change by the names of the record and the member, not by their ids", async () => {
  vi.spyOn(api, "get").mockResolvedValue({ ...proposal, changes: [change, { ...change, domain_kind: "person", audience_id: "elsewhere", expected_grant_id: null }] });
  render(panel());
  expect(await screen.findByText((_, line) => line?.textContent === "Finanzdaten · WEG-Kreis · Lindenweg 4 · Anna Weber")).toBeVisible();
  expect(screen.getByText((_, line) => line?.textContent === "Kontaktdaten · Eintrag noch nicht geladen · Anna Weber")).toBeVisible();
  expect(screen.getByText("Bisherige Freigabe: Lesen, Vorbereiten")).toBeVisible();
  expect(screen.queryByText(/old|elsewhere/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("checkbox"));
  expect(screen.getByRole("button", { name: "Freigabevorschlag verbindlich annehmen" })).toBeDisabled();
  expect(screen.getByText(/Annehmen ist erst möglich/)).toBeVisible();
});

it("waits for the entries and member names, including when a loaded area is unreadable", async () => {
  vi.spyOn(api, "get").mockResolvedValue(proposal);
  const { rerender } = render(panel(false));
  const accept = await screen.findByRole("button", { name: "Freigabevorschlag verbindlich annehmen" });
  fireEvent.click(screen.getByRole("checkbox"));
  expect(accept).toBeDisabled();
  rerender(<AccessGrantProposalPanel {...panel().props} memberLoaded={()=>false} memberName={()=>"Teammitglied nicht verfügbar"} />);
  expect(accept).toBeDisabled();
  rerender(<AccessGrantProposalPanel {...panel().props} items={[{ ...items[0], label: null }, items[1]]} />);
  expect(screen.getByText(/Bezeichnung nicht verfügbar/)).toBeVisible();
  expect(accept).toBeEnabled();
});

it("gates drafts on reviewed complete evidence and preserves the request after response loss",async()=>{
  vi.spyOn(api,"get").mockResolvedValue(null);
  const post=vi.spyOn(api,"post").mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce(proposal);
  const view=render(panel(false,false));
  const select=await screen.findByLabelText("Datenbereich");
  expect(select).toBeDisabled();view.rerender(panel());
  chooseOption(select, "scope:s");
  chooseOption(screen.getByLabelText("Teammitglied"), "u");
  fireEvent.click(screen.getByLabelText("Exportieren"));
  fireEvent.click(screen.getByRole("button",{name:"Änderung vormerken"}));
  fireEvent.click(screen.getByRole("button",{name:"Vorschlag zur Prüfung speichern"}));
  await screen.findByText(/Vorschlag nicht bestätigt/);
  fireEvent.click(screen.getByRole("button",{name:"Vorschlag zur Prüfung speichern"}));
  await screen.findByRole("button",{name:"Freigabevorschlag verbindlich annehmen"});
  expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  expect(post.mock.calls[0][1]).toMatchObject({changes:[{expected_grant_id:"old",capabilities:["export","read"]}]});
});

it("loads a saved proposal and requires explicit acceptance with durable retry",async()=>{
  vi.spyOn(api,"get").mockResolvedValue(proposal);
  const post=vi.spyOn(api,"post").mockRejectedValueOnce(new Error("lost")).mockResolvedValueOnce({id:"a",accepted_at:"2026-10-02T12:00:00Z",results:[]});
  render(panel());
  const accept=await screen.findByRole("button",{name:"Freigabevorschlag verbindlich annehmen"});
  expect(accept).toBeDisabled();fireEvent.click(screen.getByRole("checkbox"));fireEvent.click(accept);
  await screen.findByText(/Annahme nicht bestätigt/);fireEvent.click(accept);
  await screen.findByText(/Annahme gespeichert/);
  expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  expect(screen.queryByRole("button",{name:"Freigabevorschlag verbindlich annehmen"})).not.toBeInTheDocument();
});

it("recovers failed loads, reports stale proposals and reloads the durable receipt",async()=>{
  const get=vi.spyOn(api,"get").mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(proposal);
  vi.spyOn(api,"post").mockRejectedValue(new ApiError(409,"stale"));
  render(panel());await screen.findByText(/Gespeicherter Vorschlag nicht verfügbar/);
  expect(screen.queryByLabelText("Datenbereich")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button",{name:"Gespeicherten Vorschlag laden"}));
  const accept=await screen.findByRole("button",{name:"Freigabevorschlag verbindlich annehmen"});
  fireEvent.click(screen.getByRole("checkbox"));fireEvent.click(accept);
  await screen.findByText(/Berechtigungen oder Prüfdaten haben sich geändert/);
  get.mockResolvedValue({...proposal,acceptance:{id:"a",accepted_at:"2026-10-02T12:00:00Z",results:[]}});
  fireEvent.click(screen.getByRole("button",{name:"Gespeicherten Vorschlag laden"}));
  await waitFor(()=>expect(screen.getByText(/Annahme gespeichert/)).toBeInTheDocument());
});

it("blocks acceptance while a reload is pending and cannot overwrite a new receipt",async()=>{
  let resolveReload!:(value:typeof proposal)=>void;
  const get=vi.spyOn(api,"get").mockResolvedValueOnce(proposal).mockImplementationOnce(()=>new Promise(resolve=>{resolveReload=resolve;}));
  const post=vi.spyOn(api,"post").mockResolvedValue({id:"a",accepted_at:"2026-10-02T12:00:00Z",results:[]});
  render(panel());const accept=await screen.findByRole("button",{name:"Freigabevorschlag verbindlich annehmen"});
  fireEvent.click(screen.getByRole("checkbox"));
  fireEvent.click(screen.getByRole("button",{name:"Gespeicherten Vorschlag laden"}));
  expect(accept).toBeDisabled();fireEvent.click(accept);expect(post).not.toHaveBeenCalled();
  await waitFor(()=>expect(get).toHaveBeenCalledTimes(2));resolveReload(proposal);
  await waitFor(()=>expect(accept).not.toBeDisabled());fireEvent.click(accept);
  await screen.findByText(/Annahme gespeichert/);expect(post).toHaveBeenCalledTimes(1);
});

it("shows the loading line and brings the refusal back into view on every press of the saved proposal", async () => {
  const scroll = vi.fn(); Element.prototype.scrollIntoView = scroll;
  try {
    vi.spyOn(api, "get").mockRejectedValue(new ApiError(503, "unavailable"));
    render(panel());
    await screen.findByRole("alert");
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: "Gespeicherten Vorschlag laden" }));
      expect(screen.getByText("Wird geladen …")).toBeVisible();
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  } finally { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); }
});
