import { chooseOption, nativeSelect } from "../test/select";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { PersonDataDomainsPage } from "./PersonDataDomainsPage";
import { api, ApiError } from "../api/client";

const state = vi.hoisted(() => ({ role: "OWNER_ADMIN", realList: false }));
vi.mock("../auth/useAuth", () => ({
  useAuth: () => ({ session: { user_id: "actor", organization_id: "org", role: state.role } }),
}));
vi.mock("../api/client", async original => ({
  ...await original<typeof import("../api/client")>(),
  api: {
    get: vi.fn(async () => ({ id: "domain", person_id: "person", label: "Kontaktbereich", reason_code: "INITIAL_SETUP", enforcement_status: "PREPARATION" })),
    post: vi.fn(),
  },
}));
vi.mock("../hooks/usePagedList", async original => {
  const actual = await original<typeof import("../hooks/usePagedList")>();
  const stub = { items: [], query: "", setQuery: vi.fn(), loading: false, error: null, nextCursor: null, reload: vi.fn(), loadMore: vi.fn() };
  // The flag holds for a whole test, so the hooks of the real list keep their order.
  return { usePagedList: (...args: Parameters<typeof actual.usePagedList>) => state.realList ? actual.usePagedList(...args) : stub };
});

afterEach(() => { cleanup(); vi.clearAllMocks(); state.role = "OWNER_ADMIN"; state.realList = false; });

describe("Contact rights reason accessibility", () => {
  it.each([
    ["/kontaktdaten-rechte", "INITIAL_SETUP"],
    ["/kontaktdaten-rechte/domain", "TEAM_ACCESS"],
  ])("names the reason selector exactly on %s", async (url, initial) => {
    render(<MemoryRouter initialEntries={[url]}><Routes>
      <Route path="/kontaktdaten-rechte" element={<PersonDataDomainsPage />} />
      <Route path="/kontaktdaten-rechte/:domainId" element={<PersonDataDomainsPage />} />
    </Routes></MemoryRouter>);
    if (initial === "TEAM_ACCESS") await screen.findByText("Kontaktbereich");
    const select = screen.getByRole("combobox", { name: /^Begründung$/ });
    expect(nativeSelect(select)).toHaveValue(initial);
    expect(nativeSelect(select).querySelectorAll("option")).toHaveLength(4);
    chooseOption(select, "TEMPORARY_ACCESS");
    expect(nativeSelect(select)).toHaveValue("TEMPORARY_ACCESS");
    expect(api.post).not.toHaveBeenCalled();
  });
});

it("names the page above the refusal for a clerk", () => {
  state.role = "CLERK";
  render(<MemoryRouter><PersonDataDomainsPage /></MemoryRouter>);
  expect(screen.getByRole("heading", { level: 1, name: "Kontaktdaten-Rechte" })).toBeVisible();
  expect(screen.getByRole("note")).toHaveTextContent("Zugriff nur für Inhaber/Admin.");
});

it.each([
  ["/kontaktdaten-rechte", "person-data-domains/page", "Noch keine Datenbereiche vorbereitet."],
  ["/kontaktdaten-rechte/domain", "/grants/page", "Noch keine Teamfreigaben vorbereitet."],
])("shows only the error and a retry after a failed first load on %s", async (path, list, empty) => {
  state.realList = true;
  let fail = true;
  vi.mocked(api.get).mockImplementation(async (url: string) => {
    if (url.includes(list) && fail) throw new ApiError(503, "Abruf fehlgeschlagen.");
    if (url === "/api/person-data-domains/domain") return { id: "domain", person_id: "person", label: "Kontaktbereich", reason_code: "INITIAL_SETUP", enforcement_status: "PREPARATION" };
    return { items: [], next_cursor: null };
  });
  render(<MemoryRouter initialEntries={[path]}><Routes>
    <Route path="/kontaktdaten-rechte" element={<PersonDataDomainsPage />} />
    <Route path="/kontaktdaten-rechte/:domainId" element={<PersonDataDomainsPage />} />
  </Routes></MemoryRouter>);
  await screen.findByText("Abruf fehlgeschlagen.");
  expect(screen.queryByText(empty)).not.toBeInTheDocument();
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  for (const card of document.querySelectorAll(".card")) expect(card).not.toBeEmptyDOMElement();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Erneut laden" }));
  expect(await screen.findByText(empty)).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
