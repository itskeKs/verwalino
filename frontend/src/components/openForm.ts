import { useCallback, useEffect, useRef } from "react";
import { focusPageHeading } from "./ui/page-focus";
import { returnOptions } from "./ui/focus-return";

const FIRST_FIELD = "input:not([type=hidden]):not(:disabled), textarea:not(:disabled), .ui-select-trigger:not(:disabled)";

/**
 * A form that a button opens on the same page; `formRef` goes on the element around its title, fields and refusals.
 * `press` notes the opening button; for the record that is already open it keeps the typed values, shows the form from
 * its start and focuses its first field, and returns true. A refused save shows why (`ui/refusal-view.ts`). When the
 * form closes and nothing else has the focus, the focus returns to the opening button, or to the page heading when the
 * button is gone; after a save it does so without moving the page, which shows the confirmation.
 */
export function useFormOpener<T extends HTMLElement = HTMLDivElement>(open: boolean) {
  const formRef = useRef<T>(null);
  const opener = useRef<HTMLElement | null>(null);
  const wasOpen = useRef(open);
  useEffect(() => {
    if (wasOpen.current === open) return;
    wasOpen.current = open;
    if (open || document.activeElement !== document.body) return;
    const button = opener.current;
    if (button?.isConnected && !button.matches(":disabled")) button.focus(returnOptions());
    else focusPageHeading();
  }, [open]);
  const press = useCallback((button: HTMLElement, sameRecord: boolean) => {
    opener.current = button;
    const form = formRef.current;
    if (sameRecord && form) {
      form.scrollIntoView?.({ block: "start" });
      form.querySelector<HTMLElement>(FIRST_FIELD)?.focus({ preventScroll: true });
    }
    return sameRecord;
  }, []);
  return { formRef, press };
}
