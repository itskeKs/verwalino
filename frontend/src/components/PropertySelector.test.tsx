import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { PropertySelector } from "./PropertySelector";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

it("shows one caption for the search and the choice and names both controls", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ items: [{ id: "1", name: "Haus" }], next_cursor: null })));
  render(<PropertySelector label="Objekt" value="" onChange={() => {}} />);
  await screen.findByRole("option", { hidden: true, name: "Haus" });
  expect(screen.getByRole("searchbox", { name: "Objekte durchsuchen" })).toHaveAttribute("placeholder", "Suchen…");
  expect(screen.getByRole("combobox", { name: "Objekt" })).toBeInTheDocument();
  expect(screen.queryByText("Objekte durchsuchen")).toBeNull();
  expect(screen.getAllByText("Objekt")).toHaveLength(1);
});

it("announces a failed load of the chosen property in the words of the other load errors", async () => {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes("/api/properties/page") ? json({ items: [], next_cursor: null }) : Promise.reject(new TypeError("Failed to fetch"))));
  render(<PropertySelector label="Objekt" value="missing" onChange={() => {}} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar.");
});
