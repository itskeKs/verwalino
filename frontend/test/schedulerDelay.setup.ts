// Capture the real timer before a test can install fake timers.
export const realTimers = { setTimeout: globalThis.setTimeout };
const immediate = globalThis.setImmediate;
const SCHEDULER_DELAY_MS = 15;

// React's scheduler captures setImmediate on first import. Restore it immediately so
// only React's scheduled work is delayed, including work in tests that use fake timers.
globalThis.setImmediate = ((callback: () => void) =>
  realTimers.setTimeout(callback, SCHEDULER_DELAY_MS)) as unknown as typeof setImmediate;
try {
  await import("react-dom/client");
} finally {
  globalThis.setImmediate = immediate;
}
