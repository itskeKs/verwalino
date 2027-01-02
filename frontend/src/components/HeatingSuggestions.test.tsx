import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import { MeterType } from "./HeatingInputs";
import { useHeatingCandidates } from "../lib/heatingInputs";
import type { HeatingConfig } from "../api/types";

it("allows arbitrary meter types and accepts suggestions only on demand", async () => {
  function Example() {
    const [value, setValue] = useState("");
    return <MeterType value={value} onChange={setValue} />;
  }
  render(<Example />);
  const user = userEvent.setup();
  const field = screen.getByRole("combobox", { name: "Zählertyp" });
  await user.type(field, "Sondertyp{Escape}");
  expect(field).toHaveValue("Sondertyp");
  await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
  expect(field).toHaveValue("WARMWASSER");
  await user.keyboard("{ArrowDown}{Escape}");
  expect(screen.queryByRole("listbox")).toBeNull();
});

it("says that the server cannot be reached, never the browser's own words, for lost heating periods", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  const config: HeatingConfig = { cost_entry_id: "c", kind: "HEATING", consumption_fraction: "0,7", base_key: "AREA", consumption_recorded: true,
    mandatory_seventy_percent: false, meter_type: "WARMWASSER", slices: [] };
  function Candidates() {
    return <p>{useHeatingCandidates("run", [config], true).sourceFor(config)?.error}</p>;
  }
  try {
    render(<Candidates />);
    expect(await screen.findByText(/^Der Server ist nicht erreichbar\./)).toBeVisible();
  } finally { vi.unstubAllGlobals(); }
});
