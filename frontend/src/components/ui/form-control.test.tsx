import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { installValidation } from "./form-control";

it("cancels every bubble and keeps the first refusal across React renders until edited", () => {
  const remove = installValidation();
  try {
    expect(screen.queryByRole("alert")).toBeNull();
    const form = (busy: boolean) => <form aria-busy={busy}><label>Titel<input required /></label><textarea required /></form>;
    const view = render(form(false));
    const [first, second] = screen.getAllByRole("textbox");
    expect(fireEvent.invalid(first)).toBe(false);
    expect(fireEvent.invalid(second)).toBe(false);
    view.rerender(form(true));
    expect(first).toHaveFocus();
    expect(first).toHaveAttribute("data-refusal", "Bitte füllen Sie dieses Feld aus.");
    expect(second).not.toHaveAttribute("data-refusal");
    expect(screen.getByRole("alert")).toHaveTextContent("Bitte füllen Sie dieses Feld aus.");
    fireEvent.input(first, { target: { value: "A" } });
    expect(first).not.toHaveAttribute("data-refusal");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.invalid(second);
    expect(second).toHaveFocus();
  } finally { remove(); }
});

it.each([
  ["email", "x", "Bitte geben Sie eine gültige E-Mail-Adresse ein."],
  ["number", "0", "Bitte einen Wert ab 1 eingeben."],
  ["number", "5", "Bitte einen Wert bis 3 eingeben."],
  ["number", "1.5", "Bitte einen gültigen Wert eingeben."],
  ["text", "x", "Bitte das verlangte Format einhalten."],
])("translates %s refusals for %s", (type, value, message) => {
  const remove = installValidation();
  try {
    const field = document.createElement("input");
    Object.assign(field, { type, pattern: "[0-9]+", min: "1", max: "3", value });
    document.body.append(field);
    expect(field.reportValidity()).toBe(false);
    expect(field.dataset.refusal).toBe(message);
    field.remove();
  } finally { remove(); }
});

it("leaves carriers and forms with their own feedback alone", () => {
  const remove = installValidation();
  try {
    const { container } = render(<><form noValidate><input required /></form><input className="ui-date-carrier" required /><select required /></>);
    for (const field of container.querySelectorAll("input,select")) expect(fireEvent.invalid(field)).toBe(true);
  } finally { remove(); }
});

it.each([
  ["tooLong", "Bitte höchstens 12 Zeichen eingeben."],
  ["tooShort", "Bitte mindestens 4 Zeichen eingeben."],
  ["badInput", "Bitte eine Zahl eingeben."],
])("translates browser-only %s states", (key, message) => {
  const remove = installValidation();
  try {
    const { container } = render(<label>Code<input minLength={4} maxLength={12} /></label>);
    const field = container.querySelector("input")!;
    // jsdom does not calculate length constraints on programmatically assigned values.
    Object.defineProperty(field, "validity", { value: { [key]: true, valid: false } });
    fireEvent.invalid(field);
    expect(field.dataset.refusal).toBe(message);
    expect(field.parentElement).toHaveAttribute("data-field-error", message);
  } finally { remove(); }
});

it.each([["0", "ab 0,01"], ["2", "bis 1,99"], ["0.015", "0,01"]])("formats numeric limits and steps for %s", (value, message) => {
  const remove = installValidation();
  try {
    render(<input type="number" min="0.01" max="1.99" step="0.01" defaultValue={value} />);
    const field = screen.getByRole<HTMLInputElement>("spinbutton");
    expect(field.reportValidity()).toBe(false);
    expect(field.dataset.refusal).toContain(message);
  } finally { remove(); }
});
