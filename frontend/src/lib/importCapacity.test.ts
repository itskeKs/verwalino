import { describe, expect, it } from "vitest";
import { importCapacityStatement, readExceededLimits } from "./importCapacity";

const headers = (values: Record<string, string>) => new Headers(values);

describe("readExceededLimits", () => {
  it("is null for an export that can be imported and for a server that says nothing", () => {
    expect(readExceededLimits(headers({ "X-Export-Importable": "true" }))).toBeNull();
    expect(readExceededLimits(headers({}))).toBeNull();
  });

  it("returns the limits the server names, in its order", () => {
    const limits = [{ name: "archive_bytes", figure: 37_748_736, limit: 26_214_400 }, { name: "rows", figure: 25_000, limit: 20_000 }];
    expect(readExceededLimits(headers({ "X-Export-Importable": "false", "X-Export-Exceeded": JSON.stringify(limits) }))).toEqual(limits);
  });

  it.each(["not json", "{}", "[1, null]", JSON.stringify([{ name: "unknown_limit", figure: 1, limit: 0 }]), JSON.stringify([{ name: "rows", figure: "25.000", limit: 20_000 }])])(
    "keeps the statement but names no limit for the unreadable list %s", value => {
      expect(readExceededLimits(headers({ "X-Export-Importable": "false", "X-Export-Exceeded": value }))).toEqual([]);
    });
});

describe("importCapacityStatement", () => {
  it("names the size in MiB and the limit, as the issue words it", () => {
    expect(importCapacityStatement([{ name: "archive_bytes", figure: 37_748_736, limit: 26_214_400 }])).toBe(
      "Dieses Archiv kann auf dieser Installation nicht wieder importiert werden: Es überschreitet die Importgrenze (Archiv 36 MiB, Grenze 25 MiB). Es bleibt gültig für eine Installation mit höherer Kapazität.");
  });

  it("writes sizes with two decimals at most and counts with the German thousands point", () => {
    expect(importCapacityStatement([
      { name: "archive_bytes", figure: 26_214_400 + 1_048_576 / 2, limit: 26_214_400 },
      { name: "document_bytes", figure: 70 * 1024 ** 2, limit: 64 * 1024 ** 2 },
      { name: "members", figure: 10_500, limit: 10_000 },
      { name: "rows", figure: 25_000, limit: 20_000 },
    ])).toBe("Dieses Archiv kann auf dieser Installation nicht wieder importiert werden: Es überschreitet die Importgrenzen "
      + "(Archiv 25,5 MiB, Grenze 25 MiB; Größtes Original 70 MiB, Grenze 64 MiB; Dateien 10.500, Grenze 10.000; Datensätze 25.000, Grenze 20.000). "
      + "Es bleibt gültig für eine Installation mit höherer Kapazität.");
  });

  it("still says that the archive cannot be imported when the server named no limit", () => {
    expect(importCapacityStatement([])).toBe("Dieses Archiv kann auf dieser Installation nicht wieder importiert werden. Es bleibt gültig für eine Installation mit höherer Kapazität.");
  });
});
