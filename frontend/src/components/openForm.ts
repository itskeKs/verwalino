import { useCallback, useEffect, useRef } from "react";
import { focusPageHeading } from "./ui/page-focus";

const FIRST_FIELD = "input:not([type=hidden]):not(:disabled), textarea:not(:disabled), .ui-select-trigger:not(:disabled)";

/**
 * A form that a button opens on the same page. `press` notes the opening button; for the record that is already open it keeps the
 * typed values, shows the form and focuses its first field, and returns true. When the form closes and nothing else has the focus,
 * the focus returns to that button, or to the page heading when the button is gone. `keepView` leaves the scroll position to a
 * page that scrolls somewhere itself after a save.
 */
export function useFormOpener<T extends HTMLElement = HTMLDivElement>(open: boolean) {
  const formRef = useRef<T>(null);
  const opener = useRef<HTMLElement | null>(null);
  const wasOpen = useRef(open);
  const stay = useRef(false);
  useEffect(() => {
    if (wasOpen.current === open) return;
    wasOpen.current = open;
    const preventScroll = stay.current;
    stay.current = false;
    if (open || document.activeElement !== document.body) return;
    const button = opener.current;
    if (button?.isConnected && !button.matches(":disabled")) button.focus({ preventScroll });
    else focusPageHeading();
  }, [open]);
  const press = useCallback((button: HTMLElement, sameRecord: boolean) => {
    opener.current = button;
    if (sameRecord) {
      formRef.current?.scrollIntoView?.({ block: "nearest" });
      formRef.current?.querySelector<HTMLElement>(FIRST_FIELD)?.focus({ preventScroll: true });
    }
    return sameRecord;
  }, []);
  const keepView = useCallback(() => { stay.current = true; }, []);
  return { formRef, press, keepView };
}
