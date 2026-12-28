import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import postcss from "postcss";
import styles from "../index.css?raw";
import { SecondFactorEnrolment } from "./SecondFactorEnrolment";
import * as endpoints from "../api/endpoints";
import { ApiError } from "../api/client";

vi.mock("qrcode", () => ({ default: { toDataURL: async () => "data:image/png;base64,qr" } }));

const codes = ["AAAA-1111", "BBBB-2222", "CCCC-3333", "DDDD-4444", "EEEE-5555",
  "FFFF-6666", "GGGG-7777", "HHHH-8888", "JJJJ-9999", "KKKK-2222"];

beforeEach(() => {
  vi.restoreAllMocks();
});
afterEach(() => { vi.unstubAllGlobals(); });

it("keeps the recovery codes visible until the user presses Fertig", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  vi.spyOn(endpoints, "confirmSecondFactorEnrolment").mockResolvedValue({ recovery_codes: codes });
  const onDone = vi.fn();
  render(<SecondFactorEnrolment onDone={onDone} />);

  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  fireEvent.change(await screen.findByLabelText("Aktueller 6-stelliger Code"), { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));

  // The codes are shown once; nothing reloads or hides them on its own.
  expect(await screen.findByText("AAAA-1111")).toBeInTheDocument();
  await waitFor(() => expect(onDone).not.toHaveBeenCalled());
  expect(screen.getByText("KKKK-2222")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "Fertig" }));
  expect(onDone).toHaveBeenCalledTimes(1);
});

it("leaves the two buttons of the recovery codes off the printout", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  vi.spyOn(endpoints, "confirmSecondFactorEnrolment").mockResolvedValue({ recovery_codes: codes });
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  fireEvent.change(await screen.findByLabelText("Aktueller 6-stelliger Code"), { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));
  const buttons = [await screen.findByRole("button", { name: "Wiederherstellungscodes drucken" }), screen.getByRole("button", { name: "Fertig" })];
  for (const item of buttons) expect(item).toBeVisible();
  // jsdom never matches `print`: the printed rules of the application are applied as they are.
  const sheet = document.createElement("style");
  postcss.parse(styles).walkAtRules("media", media => { if (media.params === "print") sheet.textContent += media.nodes!.join(""); });
  document.head.append(sheet);
  try {
    for (const item of buttons) expect(item).not.toBeVisible();
    expect(screen.getByText("AAAA-1111")).toBeVisible();
  } finally {
    sheet.remove();
  }
});

it("spaces label, field and button like the other forms, also outside the public card", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  const field = await screen.findByLabelText("Aktueller 6-stelliger Code");
  // Label and input share the caption stack (6 px); the form separates its blocks by 16 px.
  // Neither depends on the .public-auth wrapper.
  expect(field.parentElement).toHaveClass("select-caption-stack");
  expect(field.closest("form")).toHaveClass("grid", "gap-4");
  expect(field.closest(".public-auth")).toBeNull();
});

it("says that the server cannot be reached when the start of the enrolment is lost", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
});

it("says that the server cannot be reached when the confirmation of the code is lost", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  fireEvent.change(await screen.findByLabelText("Aktueller 6-stelliger Code"), { target: { value: "123456" } });
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Der Server ist nicht erreichbar. Bitte prüfen Sie die Verbindung und versuchen Sie es erneut.");
  expect(screen.getByLabelText("Aktueller 6-stelliger Code")).toHaveValue("123456");
});

it("prints the secret in groups of four that are not split by the line break", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXPAB", otpauth_uri: "otpauth://totp/x" });
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  const secret = (await screen.findByText(/^JBSW/)).closest("code")!;
  expect(secret.textContent).toMatch(/^(\S{4} )*\S{1,4}$/);
  expect(secret.textContent!.replaceAll(" ", "")).toBe("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXPAB");
  // The class that breaks an ungrouped key anywhere would break the groups as well.
  expect(secret).toHaveClass("!break-normal");
});

it("marks the code field and gives it the refusal as its description while the refusal is shown", async () => {
  vi.spyOn(endpoints, "startSecondFactorEnrolment").mockResolvedValue({ secret: "SECRETKEY", otpauth_uri: "otpauth://totp/x" });
  vi.spyOn(endpoints, "confirmSecondFactorEnrolment")
    .mockRejectedValueOnce(new ApiError(403, "Der Code ist falsch."))
    .mockResolvedValueOnce({ recovery_codes: codes });
  render(<SecondFactorEnrolment />);
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor einrichten" }));
  const field = await screen.findByLabelText("Aktueller 6-stelliger Code");
  expect(field).not.toHaveAttribute("aria-invalid");
  fireEvent.change(field, { target: { value: "123456" } });
  fireEvent.click(screen.getByRole("button", { name: "Zweiten Faktor bestätigen" }));
  const refusal = await screen.findByRole("alert");
  expect(field).toHaveAttribute("aria-invalid", "true");
  expect(field.getAttribute("aria-describedby")).toBe(refusal.id);
  expect(field).toHaveAccessibleDescription("Der Code ist falsch.");
});
