import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { SearchChoice } from "./SearchChoice";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("exposes exactly one accessible search and choice name without repeating the search as a group", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ items: [{ id: "1", name: "Haus" }], next_cursor: null }), { status: 200, headers: { "Content-Type": "application/json" } })));
  render(<SearchChoice<{ id: string; name: string }> endpoint="/api/properties/page" label="Objekt" value={null} onChange={() => {}} display={item => item.name} />);
  await screen.findByRole("option", { hidden: true, name: "Haus" });
  expect(screen.getAllByRole("searchbox", { name: "Objekt suchen" })).toHaveLength(1);
  expect(screen.getAllByRole("combobox", { name: "Objekt" })).toHaveLength(1);
  expect(screen.queryByRole("group", { name: "Objekt suchen" })).toBeNull();
  // One visible caption for the search and the choice.
  expect(screen.getAllByText("Objekt")).toHaveLength(1);
  expect(screen.queryByText("Objekt suchen")).toBeNull();
});
