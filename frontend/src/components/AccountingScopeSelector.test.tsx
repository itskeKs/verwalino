import { chooseOption, nativeSelect } from "../test/select";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { AccountingScopeSelector } from "./AccountingScopeSelector";

const scope = (id: string) => ({ id, label: id, scope_type: "WEG", valid_from: "2025-01-01", valid_to: null });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
function Form() {
  const [property, setProperty] = useState("property-a");
  const [value, setValue] = useState<string | null>(null);
  return <><button onClick={() => { setProperty("property-b"); setValue(null); }}>Change property</button>
    <AccountingScopeSelector key={property} propertyId={property} value={value} onChange={setValue} kind="WEG" />
    <output>{value || "No scope selected"}</output></>;
}

it("requests exact preparable choices, preserves searched selection and clears it on property change", async () => {
  const requests: URL[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string) => {
    const url = new URL(input, "http://test"); requests.push(url);
    const id = url.searchParams.get("property_id") === "property-b" ? "scope-b" : url.searchParams.get("q") ? "scope-search" : "scope-a";
    return new Response(JSON.stringify({ items: [scope(id)], next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  render(<Form />);
  await screen.findByRole("option", { hidden: true, name: /scope-a/ });
  const choice = screen.getByRole("combobox", { name: "Abrechnungskreis" });
  chooseOption(choice, "scope-a");
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "search" } });
  await screen.findByRole("option", { hidden: true, name: /scope-search/ });
  expect(nativeSelect(choice)).toHaveValue("scope-a");
  expect(requests[0].searchParams.get("capability")).toBe("prepare");
  expect(requests[0].searchParams.get("financial_creation")).toBe("true");
  expect(requests[0].searchParams.get("scope_type")).toBe("WEG");
  fireEvent.click(screen.getByText("Change property"));
  await screen.findByRole("option", { hidden: true, name: /scope-b/ });
  expect(nativeSelect(screen.getByRole("combobox", { name: "Abrechnungskreis" }))).toHaveValue("");
  expect(screen.queryByRole("option", { hidden: true, name: /scope-a/ })).toBeNull();
  expect(screen.getByText("No scope selected")).toBeInTheDocument();
});

it.each([["MIET", "Mietobjekt"], ["WEG", "WEG"], ["SEV", "SEV"], ["MISCH", "Mischobjekt"]])("shows the type %s of a scope as „%s“, never as the code", async (code, label) => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [{ ...scope("scope-a"), scope_type: code }], next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } })));
  render(<AccountingScopeSelector propertyId="property-a" value={null} onChange={() => {}} />);
  expect((await screen.findByRole("option", { hidden: true, name: /scope-a/ })).textContent).toBe(`scope-a · ${label} · 01.01.2025 – offen`);
});

it("names the choice by the label of its form when one is given", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [scope("scope-a")], next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } })));
  render(<AccountingScopeSelector propertyId="property-a" value={null} onChange={() => {}} kind="WEG" label="Abrechnungskreis der Sonderumlage" />);
  await screen.findByRole("option", { hidden: true, name: /scope-a/ });
  expect(screen.getByRole("combobox", { name: "Abrechnungskreis der Sonderumlage" })).toBeVisible();
  expect(screen.getByRole("searchbox", { name: "Abrechnungskreis der Sonderumlage suchen" })).toBeVisible();
  expect(screen.queryByRole("combobox", { name: "Abrechnungskreis" })).toBeNull();
});

it("tells why nothing is on offer where a page asks for it, and stays silent once a scope is available", async () => {
  const answer = (items: unknown[]) => vi.fn(async () => new Response(JSON.stringify({ items, next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", answer([]));
  const { unmount } = render(<MemoryRouter><AccountingScopeSelector propertyId="property-a" value={null} onChange={() => {}} capability="read" explainNone /></MemoryRouter>);
  expect(await screen.findByText(/Es steht kein Abrechnungskreis zur Auswahl/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Teamrechte" })).toHaveAttribute("href", "/berechtigungen/teamrechte");
  expect(screen.getByText(/das Recht „Lesen“/)).toBeVisible();
  unmount();
  vi.stubGlobal("fetch", answer([scope("scope-a")]));
  render(<MemoryRouter><AccountingScopeSelector propertyId="property-a" value={null} onChange={() => {}} explainNone /></MemoryRouter>);
  await screen.findByRole("option", { hidden: true, name: /scope-a/ });
  expect(screen.queryByText(/Es steht kein Abrechnungskreis zur Auswahl/)).toBeNull();
});
