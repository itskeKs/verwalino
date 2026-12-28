/** Where the focus goes back to when the element that had it goes away: the last control the user focused or pressed outside a
 *  dialog, and whether going back there may move the page. One tracker for the dialogs, the forms and the closable notices,
 *  installed once for the module's lifetime. */
const dialogSelector = "dialog, [role=dialog], [role=alertdialog]";
const interactiveSelector = "button, a[href], [role=button], input, select, textarea, [tabindex]";
// The close button of a notice leaves with the notice, so it is never a control to go back to.
const leavingSelector = ".notice-close";
let lastFocused: HTMLElement | null = null;
let lastPointer: HTMLElement | null = null;
let lastWasPointer = false;
// A dialog forgets the interaction when it closes. The confirmation of what it did appears after that and still has to know
// where the user was: the control the last dialog went back to.
let dialogOpener: HTMLElement | null = null;
// Set when a save confirmation appears, until the user acts again: the focus that goes back after a save must not move the
// page, which shows the confirmation at its place.
let confirmed = false;

export function noteConfirmation() {
  confirmed = true;
}

/** How a focus goes back to a button after its form or dialog has left. */
export function returnOptions(): FocusOptions | undefined {
  return confirmed ? { preventScroll: true } : undefined;
}

function acted() {
  confirmed = false;
}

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
  document.addEventListener("pointerdown", acted, true);
  document.addEventListener("keydown", acted, true);
  import.meta.hot?.dispose(() => {
    document.removeEventListener("focusin", rememberFocus, true);
    document.removeEventListener("click", rememberFocus, true);
    document.removeEventListener("pointerdown", rememberPointer, true);
    document.removeEventListener("pointerdown", acted, true);
    document.removeEventListener("keydown", acted, true);
  });
}

export function recentControl() {
  const candidates = lastWasPointer ? [lastPointer, lastFocused] : [lastFocused, lastPointer];
  return candidates.find(target => target?.isConnected && !target.closest(dialogSelector)) ?? null;
}

export function forgetRecentControl(returnedTo: HTMLElement | null) {
  lastFocused = null;
  lastPointer = null;
  dialogOpener = returnedTo;
}

/** The control that a message which appears now came from: the one used last, else the one the last dialog went back to. */
export function originControl() {
  const origin = (lastWasPointer ? lastPointer : lastFocused) ?? dialogOpener;
  return origin?.isConnected && !origin.closest(dialogSelector) ? origin : null;
}

/** What took the place of a form that closed on saving: the controls that follow `notice` in its own card, in reading order.
 *  A control in a list belongs to a record and is never taken: the next keystroke would act on a record the user did not
 *  choose. Read them before the notice leaves. */
export function controlsInPlace(notice: HTMLElement | null) {
  const card = notice?.closest(".card");
  return Array.from(card?.querySelectorAll<HTMLElement>(interactiveSelector) ?? []).filter(control => {
    const list = control.closest("table, ul, ol");
    return !notice!.contains(control) && notice!.compareDocumentPosition(control) & Node.DOCUMENT_POSITION_FOLLOWING
      && !(list && card!.contains(list));
  });
}

export function canTakeFocus(control: HTMLElement | null): control is HTMLElement {
  return !!control?.isConnected && !control.matches(":disabled, .notice-close") && !control.closest("[hidden], [inert]")
    && (control.checkVisibility?.({ visibilityProperty: true }) ?? true);
}
