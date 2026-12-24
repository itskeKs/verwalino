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

type Props = { tone: keyof typeof tones; children: ReactNode } & (
  // `sticky`: the confirmation of a save stays at the top edge while the form it came from is far down the page. It sits over
  // the content below it, so it always has the way out: the „Schließen“ button, and the next edit of any field closes it too.
  // Every save confirmation of a page is `sticky` with `onClose` (DESIGN.md "Notices"). The button leaves with the notice: when
  // it had the focus, the focus goes to the page heading instead of falling to the document body.
  { sticky: true; onClose: () => void } | { sticky?: false; onClose?: () => void }
);

export function Notice({ tone, sticky, onClose, children }: Props) {
  const { role, icon: Icon } = tones[tone];
  const notice = useRef<HTMLDivElement>(null);
  const close = useEffectEvent(() => onClose?.());
  useEffect(() => {
    if (!sticky) return;
    function edited(event: Event) {
      if (!(event.target instanceof Node && notice.current?.contains(event.target))) close();
    }
    document.addEventListener("input", edited, true);
    document.addEventListener("change", edited, true);
    return () => {
      document.removeEventListener("input", edited, true);
      document.removeEventListener("change", edited, true);
    };
  }, [sticky]);
  return <div ref={notice} role={role} className="ui-notice" data-tone={tone} data-sticky={sticky || undefined} data-closable={onClose ? true : undefined}>
    <Icon aria-hidden="true" size={20} />
    <div>{children}</div>
    {onClose && <button type="button" className="notice-close" onClick={() => { onClose(); setTimeout(focusPageHeading); }}>
      <X aria-hidden="true" size={18} />
      <span className="sr-only">Schließen</span>
    </button>}
  </div>;
}
