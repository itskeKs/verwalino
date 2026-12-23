import { render } from "@testing-library/react";
import { expect, it } from "vitest";
import { Button } from "./button";

it.each([
  ["primary", "btn--primary"], ["outline", ""],
  ["ghost", "btn--ghost"], ["destructive", "btn--danger"],
] as const)("uses only shared classes for %s at every size", (variant, modifier) => {
  for (const size of ["sm", "md", "lg"] as const) {
    const view = render(<Button variant={variant} size={size} />);
    const expected = ["btn", modifier, size === "sm" && "btn--small"].filter(Boolean);
    expect(Array.from(view.getByRole("button").classList).sort()).toEqual(expected.sort());
    view.unmount();
  }
});
