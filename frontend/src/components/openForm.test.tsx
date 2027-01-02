import { useState } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { useFormOpener } from "./openForm";
import { Notice } from "./ui/notice";

function Page() {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(false);
  const { formRef, press } = useFormOpener(open);
  return <main>
    <h1>Personen</h1>
    <button onClick={event => { setSaved(false); press(event.currentTarget, open); setOpen(true); }}>Bearbeiten</button>
    {open && <div ref={formRef}>
      <button onClick={() => { setSaved(true); setOpen(false); }}>Speichern</button>
      <button onClick={() => setOpen(false)}>Abbrechen</button>
    </div>}
    {saved && <Notice tone="success" confirmation onClose={() => setSaved(false)}>Person gespeichert.</Notice>}
  </main>;
}

it("returns the focus without moving the page after a save, and as usual after „Abbrechen“", async () => {
  const user = userEvent.setup();
  render(<Page />);
  const focus = vi.spyOn(HTMLElement.prototype, "focus");
  const opener = screen.getByRole("button", { name: "Bearbeiten" });
  await user.click(opener);
  await user.click(screen.getByRole("button", { name: "Speichern" }));
  expect(focus.mock.contexts.at(-1)).toBe(opener);
  expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
  // The next action of the user ends it: „Abbrechen“ goes back to the button wherever it stands.
  await user.click(opener);
  await user.click(screen.getByRole("button", { name: "Abbrechen" }));
  expect(focus.mock.contexts.at(-1)).toBe(opener);
  expect(focus).toHaveBeenLastCalledWith(undefined);
});
