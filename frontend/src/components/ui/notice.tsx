import { useEffect, useEffectEvent, useRef, type ReactNode } from "react";
import { CircleCheck, CircleAlert, Info, TriangleAlert, X } from "lucide-react";
import { focusPageHeading } from "./page-focus";
import { canTakeFocus, controlsInPlace, noteConfirmation, originControl } from "./focus-return";
import "./notice.css";

/** The focus fell to the body with the closed notice: to the first of `controls` that can take it, else to the page heading.
 *  The page does not move. */
function returnFocus(controls: (HTMLElement | null)[]) {
  if (document.activeElement !== document.body) return;
  controls.find(canTakeFocus)?.focus({ preventScroll: true });
  focusPageHeading();
}

const tones = {
  info: { role: "note", icon: Info },
  warning: { role: "note", icon: TriangleAlert },
  success: { role: "status", icon: CircleCheck },
  error: { role: "alert", icon: CircleAlert },
};

type Props = { tone: keyof typeof tones; children: ReactNode; id?: string;
  // The message of a public form takes the focus when it appears and when its text changes, so a refused submission is read first.
  autoFocus?: boolean;
  // The refusal of an action: it comes into view when it appears, so a button at the lower edge of the screen (or one far
  // from the message) does not leave it unread.
  inView?: boolean;
  // An information or warning that appears while the page is read is announced: `status` instead of `note`.
  live?: boolean } & (
  // `confirmation`: the confirmation of a save. It stands at its place in the form and scrolls with the content, never over it,
  // and comes into view once when it appears. It has the way out: the „Schließen“ button, and the next edit of any field closes
  // it too. Every save confirmation of a page is one, with `onClose` (DESIGN.md "Notices"). The button leaves with the notice:
  // when it had the focus, the focus goes back to where the message came from (`returnFocus`) instead of falling to the body.
  { confirmation: true; onClose: () => void } | { confirmation?: false; onClose?: () => void }
);

export function Notice({ tone, confirmation, onClose, children, id, autoFocus, inView, live }: Props) {
  const { role, icon: Icon } = tones[tone];
  const notice = useRef<HTMLDivElement>(null);
  const close = useEffectEvent(() => onClose?.());
  useEffect(() => {
    if (!confirmation) return;
    let pending: ReturnType<typeof setTimeout> | undefined;
    function edited(event: Event) {
      if (event.target instanceof Node && notice.current?.contains(event.target)) return;
      // Not within the event: a native input event runs the microtasks between its listeners, so the re-render that closing
      // starts would put the controlled field back to its old value before its own onChange saw the keystroke.
      pending ??= setTimeout(() => { pending = undefined; close(); });
    }
    document.addEventListener("input", edited, true);
    document.addEventListener("change", edited, true);
    return () => {
      clearTimeout(pending);
      document.removeEventListener("input", edited, true);
      document.removeEventListener("change", edited, true);
    };
  }, [confirmation]);
  useEffect(() => {
    if (autoFocus) notice.current?.focus();
  }, [autoFocus, children]);
  // Only a text can be compared between renders; other content counts as the same message, so a re-render never scrolls.
  const message = typeof children === "string" ? children : null;
  // Where the message came from is taken when it appears: on the way to „Schließen“ the keyboard passes other controls.
  const origin = useRef<HTMLElement | null>(null);
  useEffect(() => {
    origin.current = originControl();
  }, [message]);
  useEffect(() => {
    if (inView) notice.current?.scrollIntoView?.({ block: "nearest" });
  }, [inView, message]);
  useEffect(() => {
    if (!confirmation) return;
    // The focus that goes back to where the form was opened leaves the page where it is; the confirmation moves it, when it
    // has to, a frame later, so that this scroll is the last one.
    noteConfirmation();
    const frame = requestAnimationFrame(() => notice.current?.scrollIntoView?.({ block: "nearest" }));
    return () => cancelAnimationFrame(frame);
  }, [confirmation, message]);
  return <div ref={notice} id={id} role={live && role === "note" ? "status" : role} tabIndex={autoFocus ? -1 : undefined} className="ui-notice" data-tone={tone} data-closable={onClose ? true : undefined}>
    <Icon aria-hidden="true" size={20} />
    <div>{children}</div>
    {onClose && <button type="button" className="notice-close" onClick={() => {
      const controls = [origin.current, ...controlsInPlace(notice.current)];
      onClose();
      setTimeout(() => returnFocus(controls));
    }}>
      <X aria-hidden="true" size={18} />
      <span className="sr-only">Schließen</span>
    </button>}
  </div>;
}
