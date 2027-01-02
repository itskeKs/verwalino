import { afterAll } from "vitest";

// Capture the real timer before a test can install fake timers.
export const realTimers = { setTimeout: globalThis.setTimeout };
const immediate = globalThis.setImmediate;
const SCHEDULER_DELAY_MS = 15;
const pending = new Set<Promise<void>>();

function schedule(callback: () => void) {
  const task = new Promise<void>((complete) => {
    realTimers.setTimeout(() => {
      try {
        callback();
      } finally {
        complete();
      }
    }, SCHEDULER_DELAY_MS);
  });
  pending.add(task);
  void task.then(() => pending.delete(task));
}

// Cleanup can leave passive effects queued. Keep jsdom alive until those callbacks and
// any further work they schedule finish. Vitest fails the hook if the queue never drains.
afterAll(async () => {
  while (pending.size) await Promise.all(pending);
}, 1_000);

// React's scheduler captures setImmediate on first import. Restore it immediately so
// only React's scheduled work is delayed, including work in tests that use fake timers.
globalThis.setImmediate = schedule as unknown as typeof setImmediate;
try {
  await import("react-dom/client");
} finally {
  globalThis.setImmediate = immediate;
}
