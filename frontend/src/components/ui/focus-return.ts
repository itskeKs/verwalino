/** Where the focus goes back to when the element that had it goes away: the last control the user focused or pressed outside a
 *  dialog. One tracker for the dialogs and the closable notices, installed once for the module's lifetime. */
const dialogSelector = "dialog, [role=dialog], [role=alertdialog]";
const interactiveSelector = "button, a[href], [role=button], input, select, textarea, [tabindex]";
// The close button of a notice leaves with the notice, so it is never a control to go back to.
const leavingSelector = ".notice-close";
let lastFocused: HTMLElement | null = null;
let lastPointer: HTMLElement | null = null;
let lastWasPointer = false;

function rememberFocus(event: FocusEvent | MouseEvent) {
  // Re-activating a restored button by keyboard fires click without a new focusin.
  if (event.type === "click" && event.target !== document.activeElement) return;
  const target = event.target;
  if (target instanceof HTMLElement && target !== document.body && !target.closest(`${dialogSelector}, ${leavingSelector}`)) {
    lastFocused = target;
    lastWasPointer = false;
  }
}

function rememberPointer(event: PointerEvent) {
  const target = event.target;
  if (!(target instanceof Element) || target.closest(`${dialogSelector}, ${leavingSelector}`)) return;
  const control = target.closest(interactiveSelector);
  if (control instanceof HTMLElement) {
    lastPointer = control;
    lastWasPointer = true;
  }
}

// Capture the interaction before a controlled dialog can disable or blur its opener, or a saved form can leave.
if (typeof document !== "undefined") {
  document.addEventListener("focusin", rememberFocus, true);
  document.addEventListener("click", rememberFocus, true);
  document.addEventListener("pointerdown", rememberPointer, true);
  import.meta.hot?.dispose(() => {
    document.removeEventListener("focusin", rememberFocus, true);
    document.removeEventListener("click", rememberFocus, true);
    document.removeEventListener("pointerdown", rememberPointer, true);
  });
}

export function recentControl() {
  const candidates = lastWasPointer ? [lastPointer, lastFocused] : [lastFocused, lastPointer];
  return candidates.find(target => target?.isConnected && !target.closest(dialogSelector)) ?? null;
}

export function forgetRecentControl() {
  lastFocused = null;
  lastPointer = null;
}

/** The controls that follow `element` within its parent, in reading order. Read them before the element leaves. */
export function controlsAfter(element: HTMLElement | null) {
  return Array.from(element?.parentElement?.querySelectorAll<HTMLElement>(interactiveSelector) ?? [])
    .filter(control => !element!.contains(control) && element!.compareDocumentPosition(control) & Node.DOCUMENT_POSITION_FOLLOWING);
}

export function canTakeFocus(control: HTMLElement | null): control is HTMLElement {
  return !!control?.isConnected && !control.matches(":disabled, .notice-close") && !control.closest("[hidden], [inert]")
    && (control.checkVisibility?.({ visibilityProperty: true }) ?? true);
}
