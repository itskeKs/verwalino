import { useState } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./dialog";
import { Notice } from "./notice";

function Rows({ onCloseAutoFocus, conditional = false }: { onCloseAutoFocus?: (event: Event) => void; conditional?: boolean }) {
  const [open, setOpen] = useState(false);
  const [secondRow, setSecondRow] = useState<"enabled" | "removed" | "disabled">("enabled");
  return <main>
    <h1>Konten</h1>
    <div><button onClick={() => setOpen(true)}>Bearbeiten</button></div>
    {secondRow !== "removed" && <div><button disabled={secondRow === "disabled"} onClick={() => setOpen(true)}><span>Bearbeiten</span></button></div>}
    <button>Weiter</button>
    {(!conditional || open) && <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <DialogTitle>Bearbeiten</DialogTitle>
        <DialogDescription>Kontodaten ändern</DialogDescription>
        <form onSubmit={event => { event.preventDefault(); setOpen(false); }}>
          <label>Name<input /></label>
          <DialogFooter><button type="submit">Speichern</button></DialogFooter>
          <button type="button" onClick={() => setOpen(false)}>Abbrechen</button>
          <button type="button" onClick={() => { setSecondRow("removed"); setOpen(false); }}>Entfernen</button>
          <button type="button" onClick={() => { setSecondRow("disabled"); setOpen(false); }}>Deaktivieren</button>
        </form>
      </DialogContent>
    </Dialog>}
  </main>;
}

async function openSecondRow(user: ReturnType<typeof userEvent.setup>) {
  const second = screen.getAllByRole("button", { name: "Bearbeiten" })[1];
  await user.tab();
  await user.tab();
  expect(second).toHaveFocus();
  await user.keyboard("{Enter}");
  const dialog = screen.getByRole("dialog", { name: "Bearbeiten" });
  expect(within(dialog).getByLabelText("Name")).toHaveFocus();
  return { second, dialog };
}

it.each(["Escape", "Abbrechen", "Schließen", "overlay", "Speichern"])("returns focus to the second row on %s and continues tabbing", async dismissal => {
  const user = userEvent.setup();
  render(<Rows />, { reactStrictMode: true });
  const { second, dialog } = await openSecondRow(user);
  if (dismissal === "Escape") await user.keyboard("{Escape}");
  else if (dismissal === "overlay") await user.click(dialog.previousElementSibling!);
  else await user.click(within(dialog).getByRole("button", { name: dismissal }));
  expect(dialog).not.toBeInTheDocument();
  await waitFor(() => expect(second).toHaveFocus());
  await user.tab();
  expect(screen.getByRole("button", { name: "Weiter" })).toHaveFocus();
});

function DeferredDialog({ open, disabled = false, onCloseAutoFocus }: { open: boolean; disabled?: boolean; onCloseAutoFocus?: (event: Event) => void }) {
  return <main>
    <h1>Konten</h1>
    <button disabled={disabled}>Bearbeiten</button>
    <Dialog open={open}>
      <DialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <DialogTitle>Bearbeiten</DialogTitle>
        <DialogDescription>Kontodaten ändern</DialogDescription>
      </DialogContent>
    </Dialog>
  </main>;
}

it("remembers a keyboard opener disabled and blurred before the dialog mounts", async () => {
  const { rerender } = render(<DeferredDialog open={false} />, { reactStrictMode: true });
  const opener = screen.getByRole("button", { name: "Bearbeiten" });
  opener.focus();
  rerender(<DeferredDialog open={false} disabled />);
  // jsdom keeps focus on a newly disabled button and ignores its blur().
  document.body.tabIndex = -1;
  document.body.focus();
  document.body.removeAttribute("tabindex");
  expect(document.body).toHaveFocus();
  rerender(<DeferredDialog open disabled />);
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  rerender(<DeferredDialog open={false} />);
  await waitFor(() => expect(opener).toHaveFocus());
});

it("returns focus to the clicked control even when clicking did not focus it", async () => {
  const user = userEvent.setup();
  render(<Rows />, { reactStrictMode: true });
  const [first, second] = screen.getAllByRole("button", { name: "Bearbeiten" });
  const headingFocus = vi.spyOn(screen.getByRole("heading", { name: "Konten" }), "focus");
  first.focus();
  first.blur();
  const label = within(second).getByText("Bearbeiten");
  fireEvent.pointerDown(label);
  fireEvent.click(label);
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(second).toHaveFocus());
  expect(headingFocus).not.toHaveBeenCalled();
});

it("returns focus to the opener after clicking inside the dialog", async () => {
  const user = userEvent.setup();
  render(<Rows />, { reactStrictMode: true });
  const { second, dialog } = await openSecondRow(user);
  await user.click(within(dialog).getByRole("button", { name: "Abbrechen" }));
  await waitFor(() => expect(second).toHaveFocus());
});

it.each([false, true])("forgets the opener after closing (caller cancels autofocus: %s)", async cancelClose => {
  const onClose = vi.fn((event: Event) => { if (cancelClose) event.preventDefault(); });
  const { rerender } = render(<DeferredDialog open={false} onCloseAutoFocus={onClose} />, { reactStrictMode: true });
  const opener = screen.getByRole("button", { name: "Bearbeiten" });
  opener.focus();
  rerender(<DeferredDialog open onCloseAutoFocus={onClose} />);
  rerender(<DeferredDialog open={false} onCloseAutoFocus={onClose} />);
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  if (!cancelClose) expect(opener).toHaveFocus();
  opener.blur();
  expect(document.body).toHaveFocus();
  rerender(<DeferredDialog open />);
  rerender(<DeferredDialog open={false} />);
  await waitFor(() => expect(screen.getByRole("heading", { name: "Konten" })).toHaveFocus());
});

it.each(["Entfernen", "Deaktivieren"])("focuses the main heading when the opener is unavailable after %s", async action => {
  const user = userEvent.setup();
  render(<Rows />, { reactStrictMode: true });
  const heading = screen.getByRole("heading", { name: "Konten" });
  const headingFocus = vi.spyOn(heading, "focus");
  const { dialog } = await openSecondRow(user);
  await user.click(within(dialog).getByRole("button", { name: action }));
  expect(dialog).not.toBeInTheDocument();
  await waitFor(() => expect(heading).toHaveFocus());
  expect(heading).toHaveAttribute("tabindex", "-1");
  expect(headingFocus).toHaveBeenCalledWith({ preventScroll: true });
});

function Saving() {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(false);
  return <main>
    <h1>Konten</h1>
    <button onClick={() => { setSaved(false); setOpen(true); }}>Bearbeiten</button>
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent>
        <DialogTitle>Bearbeiten</DialogTitle>
        <DialogDescription>Kontodaten ändern</DialogDescription>
        <button type="button" onClick={() => { setSaved(true); setOpen(false); }}>Speichern</button>
      </DialogContent>
    </Dialog>
    {saved && <Notice tone="success" confirmation onClose={() => setSaved(false)}>Bankkonto gespeichert.</Notice>}
  </main>;
}

it("returns the focus to the opener without moving the page after a save, which shows its confirmation", async () => {
  const user = userEvent.setup();
  render(<Saving />, { reactStrictMode: true });
  const opener = screen.getByRole("button", { name: "Bearbeiten" });
  await user.click(opener);
  const focus = vi.spyOn(opener, "focus");
  await user.click(screen.getByRole("button", { name: "Speichern" }));
  await waitFor(() => expect(opener).toHaveFocus());
  expect(focus).toHaveBeenLastCalledWith({ preventScroll: true });
});

it("honors a caller that cancels close autofocus", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn((event: Event) => event.preventDefault());
  render(<Rows onCloseAutoFocus={onClose} />, { reactStrictMode: true });
  await openSecondRow(user);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(document.body).toHaveFocus();
});

it("preserves focus deliberately placed outside the closing dialog", async () => {
  const user = userEvent.setup();
  const onClose = vi.fn(() => screen.getByRole("button", { name: "Weiter" }).focus());
  render(<Rows onCloseAutoFocus={onClose} />, { reactStrictMode: true });
  await openSecondRow(user);
  await user.keyboard("{Escape}");
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(screen.getByRole("button", { name: "Weiter" })).toHaveFocus();
});

it("restores focus when the entire dialog root is conditionally unmounted", async () => {
  const user = userEvent.setup();
  render(<Rows conditional />, { reactStrictMode: true });
  const { second, dialog } = await openSecondRow(user);
  await user.keyboard("{Escape}");
  expect(dialog).not.toBeInTheDocument();
  await waitFor(() => expect(second).toHaveFocus());
});

it("marks the close icon so that designs with inset rings keep its outer focus ring", async () => {
  const user = userEvent.setup();
  render(<Rows />);
  await openSecondRow(user);
  expect(screen.getByRole("button", { name: "Schließen" })).toHaveClass("dialog-close");
});

it("anchors the dialog at the top and keeps the actions and close control available", async () => {
  render(<Rows />);
  const { dialog } = await openSecondRow(userEvent.setup());
  expect(dialog.className).not.toContain("translate-y");
  expect(dialog).toHaveClass("dialog-content");
  expect(within(dialog).getByText("Speichern").parentElement).toHaveClass("actions", "sticky", "bottom-0");
  expect(within(dialog).getByRole("button", { name: "Schließen" })).toHaveClass("dialog-close");
});
