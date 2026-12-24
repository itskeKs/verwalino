/**
 * A disclosure or a file button that was focused with the keyboard keeps `:focus-visible` when the mouse presses
 * it, because focus does not move. A press marks that control with `data-pointer`, which the stylesheets read to
 * leave the ring out; the next key press removes every mark and the ring returns with the keyboard. The handler
 * only sets and removes that attribute: it never blurs or focuses anything, so selects, suggestions and date
 * fields inside a label keep their own focus handling. A checkbox or radio needs nothing: the browser already
 * drops its ring when the mouse presses its label.
 */
const MARK = "data-pointer";
const MARKED = `summary[${MARK}], .ui-file-input[${MARK}]`;

export function installPointerFocus() {
  function clear() {
    for (const control of document.querySelectorAll(MARKED)) control.removeAttribute(MARK);
  }
  function press(event: PointerEvent) {
    clear();
    if (!(event.target instanceof Element)) return;
    const pressed = event.target.closest("summary, .ui-file-button");
    (pressed?.matches("summary") ? pressed : pressed?.querySelector(".ui-file-input"))?.setAttribute(MARK, "");
  }
  document.addEventListener("pointerdown", press, true);
  document.addEventListener("keydown", clear, true);
  return () => {
    document.removeEventListener("pointerdown", press, true);
    document.removeEventListener("keydown", clear, true);
    clear();
  };
}
