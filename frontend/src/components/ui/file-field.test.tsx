import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { FileField } from "./file-field";

it("retains the input name and reports a single filename or the number of files", async () => {
  const user = userEvent.setup();
  render(<FileField caption="Belege" multiple name="docs" required accept=".pdf" />);
  const field = screen.getByLabelText("Belege");
  expect(field).toHaveAttribute("name", "docs");
  expect(field).toBeRequired();
  expect(screen.getByText("Keine Datei ausgewählt")).toBeVisible();
  const files = [1, 2, 3].map(n => new File(["x"], n + ".pdf", { type: "application/pdf" }));
  await user.upload(field, files[0]);
  expect(screen.getByText("1.pdf")).toBeVisible();
  await user.upload(field, files);
  expect(screen.getByText("3 Dateien ausgewählt")).toBeVisible();
});

it("clears the visible filename when the upload resets the input", async () => {
  render(<FileField caption="Beleg" />);
  const input = screen.getByLabelText<HTMLInputElement>("Beleg");
  await userEvent.upload(input, new File(["x"], "beleg.pdf"));
  expect(screen.getByText("beleg.pdf")).toBeVisible();
  input.value = "";
  fireEvent.input(input);
  expect(screen.getByText("Keine Datei ausgewählt")).toBeVisible();
});

it("reads the selection after a consumer clears a refused file", async () => {
  render(<FileField caption="Beleg" onChange={event => { event.currentTarget.value = ""; }} />);
  await userEvent.upload(screen.getByLabelText("Beleg"), new File(["x"], "wrong.txt"));
  expect(screen.getByText("Keine Datei ausgewählt")).toBeVisible();
});

it("names the files a consumer holds while the input is empty", async () => {
  const { rerender } = render(<FileField caption="Beleg" heldStatus="beleg.pdf" />);
  expect(screen.getByText("beleg.pdf")).toBeVisible();
  expect(screen.queryByText("Keine Datei ausgewählt")).toBeNull();
  rerender(<FileField caption="Beleg" />);
  expect(screen.getByText("Keine Datei ausgewählt")).toBeVisible();
});
