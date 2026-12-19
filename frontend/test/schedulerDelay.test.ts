import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, relative, resolve } from "node:path";
import { setImmediate as setImmediateOfNode } from "node:timers";
import { promisify } from "node:util";
import { createElement } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";
import { DELAY_ALL_ENV, SCHEDULER_DELAY_EXEMPT, SCHEDULER_DELAY_MS } from "./schedulerDelay";

// Guard of issue #426: every test file runs with React's scheduler delayed, except the files in
// SCHEDULER_DELAY_EXEMPT. This file keeps that list honest, so that it can only shrink.
const root = resolve(import.meta.dirname, "..");
const listed = SCHEDULER_DELAY_EXEMPT.map((entry) => entry.file);
const PROBE_TIMEOUT_MS = 600_000;
const PROBE_ATTEMPTS = 5;

// Runs the given test files in a vitest of their own with the delay on for every file, exempt or not, and
// returns each file's status. The run exits non-zero when a file fails, which is what a listed file has to do.
async function probe(files: string[]): Promise<Map<string, string>> {
  const folder = await mkdtemp(join(tmpdir(), "verwalino-scheduler-delay-"));
  try {
    const report = join(folder, "report.json");
    const env: NodeJS.ProcessEnv = { ...process.env, [DELAY_ALL_ENV]: "1" };
    for (const key of Object.keys(env)) if (key.startsWith("VITEST")) delete env[key];
    let stderr = "";
    try {
      await promisify(execFile)(
        process.execPath,
        [resolve(root, "node_modules/vitest/vitest.mjs"), "run", ...files, "--reporter=json", `--outputFile=${report}`, "--maxWorkers=4"],
        { cwd: root, env, timeout: PROBE_TIMEOUT_MS },
      );
    } catch (error) {
      const failure = error as { killed?: boolean; stderr?: string };
      stderr = failure.killed ? `timed out after ${PROBE_TIMEOUT_MS} ms` : String(failure.stderr ?? error);
    }
    const text = await readFile(report, "utf8").catch(() => {
      throw new Error(`The probe run of the exempt files wrote no report:\n${stderr}`);
    });
    const results = (JSON.parse(text) as { testResults: { name: string; status: string }[] }).testResults;
    return new Map(results.map((result) => [relative(root, result.name), result.status]));
  } finally {
    await rm(folder, { recursive: true, force: true });
  }
}

describe("scheduler delay", () => {
  it("delays the work React hands to its scheduler in a file that is not exempt", async () => {
    // Outside `act` React renders from a scheduler task. Without the delay that task runs right after a plain
    // `setImmediate` callback queued at the same moment; with it, `SCHEDULER_DELAY_MS` later.
    const flags = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    const inActEnvironment = flags.IS_REACT_ACT_ENVIRONMENT;
    flags.IS_REACT_ACT_ENVIRONMENT = false;
    const reactRoot = createRoot(document.createElement("div"));
    try {
      const plain = new Promise<number>((done) => setImmediateOfNode(() => done(performance.now())));
      const rendered = new Promise<number>((done) => {
        const Probe = () => {
          done(performance.now());
          return null;
        };
        reactRoot.render(createElement(Probe));
      });
      const [plainAt, renderedAt] = await Promise.all([plain, rendered]);
      expect(renderedAt - plainAt).toBeGreaterThanOrEqual(SCHEDULER_DELAY_MS - 1);
    } finally {
      reactRoot.unmount();
      flags.IS_REACT_ACT_ENVIRONMENT = inActEnvironment;
    }
  });
});

describe("scheduler delay exemptions", () => {
  it("lists each file once, in sorted order, with a reason", () => {
    expect(listed, "list the files once each, sorted").toEqual([...new Set(listed)].sort());
    expect(
      SCHEDULER_DELAY_EXEMPT.filter((entry) => !/^src\/.+\.test\.tsx?$/.test(entry.file) || entry.reason.trim() === ""),
      "every entry is a frontend/src test file with a reason",
    ).toEqual([]);
  });

  it("lists only files that exist", () => {
    expect(
      listed.filter((file) => !existsSync(resolve(root, file))),
      "remove the entry of a deleted or renamed test file",
    ).toEqual([]);
  });

  it(
    "lists only files that fail under the delay",
    async () => {
      // A race fails most runs, not every one: a file stays listed when it fails in one of a few attempts.
      let notFailed = listed;
      for (let attempt = 1; attempt <= PROBE_ATTEMPTS && notFailed.length > 0; attempt++) {
        const status = await probe(notFailed);
        notFailed = notFailed.filter((file) => status.get(file) !== "failed");
      }
      expect(
        notFailed,
        `these files do not fail with the scheduler delayed by ${SCHEDULER_DELAY_MS} ms: remove their entries from SCHEDULER_DELAY_EXEMPT`,
      ).toEqual([]);
    },
    PROBE_TIMEOUT_MS * PROBE_ATTEMPTS + 30_000,
  );
});
