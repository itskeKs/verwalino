import { createElement } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { realTimers } from "./schedulerDelay.setup";

it("schedules React's work with a 15 ms delay", async () => {
  // Outside act, React hands the render to the scheduler. Check the timer it requests
  // directly, since a busy runner can delay an ordinary callback by 15 ms too.
  const timer = vi.spyOn(realTimers, "setTimeout");
  const flags = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const previous = flags.IS_REACT_ACT_ENVIRONMENT;
  flags.IS_REACT_ACT_ENVIRONMENT = false;
  const root = createRoot(document.createElement("div"));
  try {
    await new Promise<void>((rendered) => {
      function Probe() {
        rendered();
        return null;
      }
      root.render(createElement(Probe));
    });
    expect(timer).toHaveBeenCalledWith(expect.any(Function), 15);
  } finally {
    root.unmount();
    flags.IS_REACT_ACT_ENVIRONMENT = previous;
    timer.mockRestore();
  }
});
