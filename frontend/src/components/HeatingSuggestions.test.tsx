import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, it } from "vitest";
import { MeterType } from "./HeatingInputs";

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
