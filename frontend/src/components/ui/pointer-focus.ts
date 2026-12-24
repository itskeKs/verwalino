/**
 * A disclosure, choice or file button that was focused with the keyboard keeps `:focus-visible` when
 * the mouse presses it, because focus does not move. A press releases that focus first; the browser
 * then focuses the pressed control by pointer, which shows no ring. The ring stays with the keyboard.
 */
export function installPointerFocus() {
  function press(event: PointerEvent) {
    const target = event.target instanceof Element ? event.target.closest("summary, label, .ui-file-button") : null;
    const control = target instanceof HTMLLabelElement ? target.control
      : target?.matches("summary") ? target : target?.querySelector("input");
    if (control && control === document.activeElement) (control as HTMLElement).blur();
  }
  document.addEventListener("pointerdown", press, true);
  return () => document.removeEventListener("pointerdown", press, true);
}
