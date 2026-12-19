import { relative, resolve, sep } from "node:path";
import { expect } from "vitest";
import { DELAY_ALL_ENV, SCHEDULER_DELAY_EXEMPT, SCHEDULER_DELAY_MS } from "./schedulerDelay";

// First setup file: the scheduler picks its timer when `react-dom` first loads it, so the timer has to
// be replaced before anything imports React, and put back right after.
const root = resolve(import.meta.dirname, "..");
const testFile = relative(root, expect.getState().testPath ?? "").split(sep).join("/");
const exempt =
  process.env[DELAY_ALL_ENV] !== "1" && SCHEDULER_DELAY_EXEMPT.some((entry) => entry.file === testFile);

if (!exempt) {
  const { setImmediate: realSetImmediate, setTimeout: realSetTimeout } = globalThis;
  // The real `setTimeout`, taken now: a test with fake timers must not stop the scheduler.
  globalThis.setImmediate = ((callback: () => void) => realSetTimeout(callback, SCHEDULER_DELAY_MS)) as unknown as typeof setImmediate;
  try {
    await import("react-dom/client");
  } finally {
    globalThis.setImmediate = realSetImmediate;
  }
}
