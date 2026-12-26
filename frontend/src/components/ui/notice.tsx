import { useEffect, useEffectEvent, useRef, type ReactNode } from "react";
import { CircleCheck, CircleAlert, Info, TriangleAlert, X } from "lucide-react";
import { focusPageHeading } from "./page-focus";
import "./notice.css";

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
  inView?: boolean } & (
  // `sticky`: the confirmation of a save stays at the top edge while the form it came from is far down the page. It sits over
  // the content below it, so it always has the way out: the „Schließen“ button, and the next edit of any field closes it too.
  // Every save confirmation of a page is `sticky` with `onClose` (DESIGN.md "Notices"). The button leaves with the notice: when
  // it had the focus, the focus goes to the page heading instead of falling to the document body.
  { sticky: true; onClose: () => void } | { sticky?: false; onClose?: () => void }
);

export function Notice({ tone, sticky, onClose, children, id, autoFocus, inView }: Props) {
  const { role, icon: Icon } = tones[tone];
  const notice = useRef<HTMLDivElement>(null);
  const close = useEffectEvent(() => onClose?.());
  useEffect(() => {
    if (!sticky) return;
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
  }, [sticky]);
  useEffect(() => {
    if (autoFocus) notice.current?.focus();
  }, [autoFocus, children]);
  // Only a text can be compared between renders; other content counts as the same message, so a re-render never scrolls.
  const message = typeof children === "string" ? children : null;
  useEffect(() => {
    if (inView) notice.current?.scrollIntoView?.({ block: "nearest" });
  }, [inView, message]);
  return <div ref={notice} id={id} role={role} tabIndex={autoFocus ? -1 : undefined} className="ui-notice" data-tone={tone} data-sticky={sticky || undefined} data-closable={onClose ? true : undefined}>
    <Icon aria-hidden="true" size={20} />
    <div>{children}</div>
    {onClose && <button type="button" className="notice-close" onClick={() => { onClose(); setTimeout(focusPageHeading); }}>
      <X aria-hidden="true" size={18} />
      <span className="sr-only">Schließen</span>
    </button>}
  </div>;
}
