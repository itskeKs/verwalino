import { describe, expect, it } from "vitest";
import { ROLE_LABELS, roleLabel } from "./roles";

describe("roleLabel", () => {
  it("names each role once", () => {
    expect(roleLabel("OWNER_ADMIN")).toBe("Inhaber/Admin");
    expect(roleLabel("CLERK")).toBe("Sachbearbeiter:in");
    expect(roleLabel("READ_ONLY")).toBe("Lesender Benutzer");
    expect(Object.keys(ROLE_LABELS)).toEqual(["OWNER_ADMIN", "CLERK", "READ_ONLY"]);
  });

  it("shows a role this client does not know as stored", () => {
    expect(roleLabel("AUDITOR")).toBe("AUDITOR");
  });
});
