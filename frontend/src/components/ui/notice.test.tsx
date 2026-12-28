import { useState } from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it } from "vitest";
import { ConfirmProvider } from "./confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./dialog";
import { Notice } from "./notice";
import { useConfirm } from "./useConfirm";

afterEach(cleanup);

type User = ReturnType<typeof userEvent.setup>;
const button = (name: string) => screen.getByRole("button", { name });

/** A save button whose confirmation appears after the press. `keep` leaves the button in place (`locked`: disabled from then
 *  on); without it the form is replaced by the button that opens it again, as in the household card. */
function Card({ keep, locked, nothingAfter, outsideCard }: { keep?: boolean; locked?: boolean; nothingAfter?: boolean; outsideCard?: boolean }) {
  const [stage, setStage] = useState<"form" | "saved" | "closed">("form");
  return <main>
    <h1>Einheit</h1>
    <section className={outsideCard ? undefined : "card"}>
      {stage === "saved" && <Notice tone="success" confirmation onClose={() => setStage("closed")}>Gespeichert.</Notice>}
      {!nothingAfter && (keep || stage !== "form") && <button type="button">Bearbeiten</button>}
      {(keep || stage === "form") && <button type="button" disabled={locked && stage !== "form"} onClick={() => setStage("saved")}>Speichern</button>}
    </section>
  </main>;
}

async function saveAndClose(user: User) {
  await user.click(button("Speichern"));
  await user.click(button("Schließen"));
}

it("gives the focus back to the control that was used before a save confirmation was closed", async () => {
  const user = userEvent.setup();
  render(<Card keep />);
  await saveAndClose(user);
  await waitFor(() => expect(button("Speichern")).toHaveFocus());
});

it.each([["gone", {}], ["disabled by then", { keep: true, locked: true }]])(
  "takes the control of the card that follows the notice when the used one is %s", async (_, props) => {
    const user = userEvent.setup();
    render(<Card {...props} />);
    await saveAndClose(user);
    await waitFor(() => expect(button("Bearbeiten")).toHaveFocus());
  });

it.each([["nothing follows the notice", { nothingAfter: true }], ["the notice stands in no card", { outsideCard: true }]])(
  "falls back to the page heading when the used control is gone and %s", async (_, props) => {
    const user = userEvent.setup();
    render(<Card {...props} />);
    await saveAndClose(user);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Einheit" })).toHaveFocus());
  });

/** Records in a card, the confirmation above them. The action of a record runs in a dialog („bearbeiten“), after a
 *  confirmation („zurücksetzen“) or removes the record („entfernen“). */
function Records() {
  const confirm = useConfirm();
  const [records, setRecords] = useState(["Anna", "Berta"]);
  const [editing, setEditing] = useState(false);
  const [saved, setSaved] = useState(false);
  async function reset() {
    setSaved(false);
    if (!await confirm({ title: "Zurücksetzen?", description: "Zweiter Faktor", action: "Jetzt zurücksetzen" })) return;
    await new Promise(resolve => setTimeout(resolve, 20)); // the request
    setSaved(true);
  }
  return <main>
    <h1>Benutzer</h1>
    <section className="card">
      {saved && <Notice tone="success" confirmation onClose={() => setSaved(false)}>Gespeichert.</Notice>}
      <table><tbody>{records.map(name => <tr key={name}><td>
        <button type="button" onClick={() => { setSaved(false); setEditing(true); }}>{name} bearbeiten</button>
        <button type="button" onClick={() => void reset()}>{name} zurücksetzen</button>
        <button type="button" onClick={() => { setRecords(records.filter(record => record !== name)); setSaved(true); }}>{name} entfernen</button>
      </td></tr>)}</tbody></table>
    </section>
    <Dialog open={editing} onOpenChange={setEditing}>
      <DialogContent>
        <DialogTitle>Bearbeiten</DialogTitle>
        <DialogDescription>Name ändern</DialogDescription>
        <DialogFooter><button type="button" onClick={() => { setSaved(true); setEditing(false); }}>Speichern</button></DialogFooter>
      </DialogContent>
    </Dialog>
  </main>;
}

const actions = {
  "a dialog": { opener: "Berta bearbeiten", accept: "Speichern" },
  "a confirmation": { opener: "Berta zurücksetzen", accept: "Jetzt zurücksetzen" },
};
const closes = {
  "the pointer": (user: User) => user.click(button("Schließen")),
  // On the way back to „Schließen“ the keyboard passes the controls of the other record.
  "the keyboard": async (user: User) => {
    const close = button("Schließen");
    for (let step = 0; step < 10 && document.activeElement !== close; step++) await user.tab({ shift: true });
    expect(close).toHaveFocus();
    await user.keyboard("{Enter}");
  },
};

it.each(Object.keys(actions).flatMap(action => Object.keys(closes).map(close => [action, close] as [keyof typeof actions, keyof typeof closes])))(
  "gives the focus back to the record whose action went through %s, closing with %s", async (action, close) => {
    const user = userEvent.setup();
    render(<ConfirmProvider><Records /></ConfirmProvider>);
    const { opener, accept } = actions[action];
    await user.click(button(opener));
    await user.click(button(accept));
    await screen.findByText("Gespeichert.");
    await waitFor(() => expect(button(opener)).toHaveFocus());
    await closes[close](user);
    await waitFor(() => expect(button(opener)).toHaveFocus());
  });

it("never takes the control of another record for the one that was used", async () => {
  const user = userEvent.setup();
  render(<ConfirmProvider><Records /></ConfirmProvider>);
  await user.click(button("Berta entfernen"));
  await user.click(button("Schließen"));
  await waitFor(() => expect(screen.getByRole("heading", { name: "Benutzer" })).toHaveFocus());
});

function TwoNotices() {
  const [shown, setShown] = useState<string | null>(null);
  return <main>
    <h1>Seite</h1>
    <button type="button" onClick={() => setShown("Erste.")}>Speichern</button>
    {shown === "Erste." && <Notice tone="success" confirmation onClose={() => setShown("Zweite.")}>Erste.</Notice>}
    {shown === "Zweite." && <Notice key="second" tone="success" confirmation onClose={() => setShown(null)}>Zweite.</Notice>}
  </main>;
}

it("does not take the close button of an earlier notice for the control that was used", async () => {
  const user = userEvent.setup();
  render(<TwoNotices />);
  await user.click(button("Speichern"));
  await user.click(button("Schließen"));
  await screen.findByText("Zweite.");
  await user.click(button("Schließen"));
  await waitFor(() => expect(button("Speichern")).toHaveFocus());
});

it.each(["info", "warning"] as const)("announces a %s notice only when it is marked live", tone => {
  const view = render(<Notice tone={tone}>Hinweis</Notice>);
  expect(screen.getByRole("note")).toBeInTheDocument();
  view.rerender(<Notice tone={tone} live>Hinweis</Notice>);
  expect(screen.getByRole("status")).toBeInTheDocument();
});
