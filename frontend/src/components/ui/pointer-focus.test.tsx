import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { installPointerFocus } from "./pointer-focus";

const view = () => render(<>
  <details><summary tabIndex={0}>Mahneinstellungen</summary>Inhalt</details>
  <label><input type="checkbox" />Wahl</label>
  <span className="ui-file-button"><input type="file" aria-label="Datei" /><span className="btn">Datei auswählen</span></span>
  <button>Knopf</button>
</>);

it("releases the focus of a disclosure, a choice and a file button that a pointer presses", () => {
  const remove = installPointerFocus();
  try {
    view();
    const summary = screen.getByText("Mahneinstellungen");
    summary.focus();
    fireEvent.pointerDown(summary);
    expect(summary).not.toHaveFocus();

    const checkbox = screen.getByRole("checkbox");
    checkbox.focus();
    fireEvent.pointerDown(screen.getByText("Wahl"));
    expect(checkbox).not.toHaveFocus();

    const file = screen.getByLabelText("Datei");
    file.focus();
    fireEvent.pointerDown(screen.getByText("Datei auswählen"));
    expect(file).not.toHaveFocus();
  } finally { remove(); }
});

it("leaves the focus of everything else, and of a control that is not pressed", () => {
  const remove = installPointerFocus();
  try {
    view();
    const button = screen.getByRole("button", { name: "Knopf" });
    button.focus();
    fireEvent.pointerDown(button);
    expect(button).toHaveFocus();

    const checkbox = screen.getByRole("checkbox");
    checkbox.focus();
    fireEvent.pointerDown(screen.getByText("Mahneinstellungen"));
    expect(checkbox).toHaveFocus();
  } finally { remove(); }
});

it("stops once removed", () => {
  installPointerFocus()();
  view();
  const summary = screen.getByText("Mahneinstellungen");
  summary.focus();
  fireEvent.pointerDown(summary);
  expect(summary).toHaveFocus();
});
