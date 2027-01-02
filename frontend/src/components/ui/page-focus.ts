/** The page heading takes the focus when the control that had it is gone (DESIGN.md "Focus return"): the first `h1` in `main`
 *  gets `tabindex="-1"`, outside the Tab order, and the page does not scroll. Does nothing while another element has the focus. */
export function focusPageHeading() {
  if (document.activeElement !== document.body) return;
  const heading = document.querySelector<HTMLElement>("main h1");
  if (!heading) return;
  heading.tabIndex = -1;
  heading.focus({ preventScroll: true });
}
