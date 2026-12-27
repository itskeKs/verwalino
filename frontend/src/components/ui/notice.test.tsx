import { useState } from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { Notice } from "./notice";

afterEach(cleanup);

/** A save button whose confirmation appears after the press. `keep` leaves the button in place; without it the form is replaced
 *  by the button that opens it again, as in the household card. */
function Card({ keep, nothingAfter }: { keep?: boolean; nothingAfter?: boolean }) {
  const [stage, setStage] = useState<"form" | "saved" | "closed">("form");
  return <main>
    <h1>Einheit</h1>
    <section>
      {stage === "saved" && <Notice tone="success" sticky onClose={() => setStage("closed")}>Gespeichert.</Notice>}
      {(keep || stage === "form") && <button type="button" onClick={() => setStage("saved")}>Speichern</button>}
      {!keep && !nothingAfter && stage !== "form" && <button type="button">Bearbeiten</button>}
    </section>
  </main>;
}

async function saveAndClose(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Speichern" }));
  await user.click(screen.getByRole("button", { name: "Schließen" }));
}

it("gives the focus back to the control that was used before a sticky notice was closed", async () => {
  const user = userEvent.setup();
  render(<Card keep />);
  await saveAndClose(user);
  await waitFor(() => expect(screen.getByRole("button", { name: "Speichern" })).toHaveFocus());
});

it("takes the control that follows the notice when the one that was used is gone", async () => {
  const user = userEvent.setup();
  render(<Card />);
  await saveAndClose(user);
  await waitFor(() => expect(screen.getByRole("button", { name: "Bearbeiten" })).toHaveFocus());
});

it("falls back to the page heading when nothing is left to take the focus", async () => {
  const user = userEvent.setup();
  render(<Card nothingAfter />);
  await saveAndClose(user);
  await waitFor(() => expect(screen.getByRole("heading", { name: "Einheit" })).toHaveFocus());
});

it.each(["info", "warning"] as const)("announces a %s notice only when it is marked live", tone => {
  const view = render(<Notice tone={tone}>Hinweis</Notice>);
  expect(screen.getByRole("note")).toBeInTheDocument();
  view.rerender(<Notice tone={tone} live>Hinweis</Notice>);
  expect(screen.getByRole("status")).toBeInTheDocument();
});
