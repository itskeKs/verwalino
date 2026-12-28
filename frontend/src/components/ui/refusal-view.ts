/**
 * The refusal of an action comes into view, wherever on the page its message stands (DESIGN.md "Choices, disclosures and field feedback").
 * One handler for every form and every button: it notes what is pressed and waits for the message that answers it, stated at
 * once or when the server has answered, and scrolls the nearest amount that shows it. After a submit the focus goes to the
 * refused field where one is marked, unless the user has gone on to another control.
 *
 * A message that answers no press (a list that failed to load, a field checked while the user types) never moves the page.
 */
const MESSAGE = '[role="alert"]:not(.sr-only)';
/** The longest wait for an answer. Whoever still looks at the page after that has gone on to something else. */
const LONGEST_WAIT = 60_000;

type Wait = {
  action: Element; form: HTMLFormElement | null; focused: Element | null;
  before: Map<Element, string>; path: string; since: number;
};

const texts = (selector: string) => new Map(Array.from(document.querySelectorAll<HTMLElement>(selector), element => [element, element.textContent ?? ""] as const)
  .filter(([, text]) => text.trim()));

export function installRefusalView() {
  let wait: Wait | undefined;
  // The message each action was last refused with: the same refusal in the same words changes nothing on the page.
  const last = new WeakMap<Element, Element>();
  const observer = new MutationObserver(answered);

  function stop() {
    wait = undefined;
    observer.disconnect();
  }

  function show(message: Element, { action, form, focused }: Wait) {
    const field = form?.querySelector<HTMLElement>('[aria-invalid="true"]');
    const at = document.activeElement;
    // The field first, which the browser scrolls to by itself; the message names it, so its scroll is the last one.
    if (field && (at === focused || at === document.body)) field.focus();
    message.scrollIntoView?.({ block: "nearest" });
    last.set(action, message);
  }

  /** The message that belongs to the refused field, else the first one of the form, else the first one of the page. */
  function pick(messages: Element[], form: HTMLFormElement | null) {
    const field = form?.querySelector('[aria-invalid="true"]');
    const named = [field?.getAttribute("aria-errormessage"), field?.getAttribute("aria-describedby")].join(" ").split(" ");
    return messages.find(message => message.id && named.includes(message.id)) ?? messages.find(message => form?.contains(message)) ?? messages[0];
  }

  function answered() {
    if (!wait) return;
    if (location.pathname !== wait.path || Date.now() - wait.since > LONGEST_WAIT) { stop(); return; }
    const changed = (selector: string) => [...texts(selector)].filter(([element, text]) => wait!.before.get(element) !== text).map(([element]) => element);
    const message = pick(changed(MESSAGE), wait.form);
    if (message) { show(message, wait); stop(); }
    // The confirmation of a success: whatever fails after it is no answer to this press.
    else if (changed('[data-tone="success"]').length) stop();
  }

  function pressed(action: Element, form: HTMLFormElement | null) {
    const own: Wait = wait = { action, form, focused: document.activeElement, before: texts(`${MESSAGE}, [data-tone="success"]`), path: location.pathname, since: Date.now() };
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    // Looked at after the handlers of the press. Nothing has changed: it was refused in the same words as before, or for a
    // field whose message already stood there. A request that is still on its way may answer with another message.
    setTimeout(() => {
      if (wait !== own) return;
      answered();
      if (wait !== own) return;
      const marked = form?.querySelector('[aria-invalid="true"]') ? pick([...form.querySelectorAll(MESSAGE)], form) : undefined;
      const same = marked ?? last.get(action);
      if (same?.isConnected && same.textContent?.trim()) show(same, own);
    });
  }

  function submitted(event: Event) {
    if (event.target instanceof HTMLFormElement) pressed(event.target, event.target);
  }
  function clicked(event: Event) {
    const button = event.target instanceof Element ? event.target.closest("button") : null;
    if (button) pressed(button, null);
  }
  document.addEventListener("submit", submitted, true);
  document.addEventListener("click", clicked, true);
  // The user has gone on: the page must not move away from the field that is being edited.
  document.addEventListener("input", stop, true);
  return () => {
    document.removeEventListener("submit", submitted, true);
    document.removeEventListener("click", clicked, true);
    document.removeEventListener("input", stop, true);
    stop();
  };
}
