import { useLayoutEffect, type RefObject } from "react";

const listGap = 8;
// A popup that scrolls within one side of its field needs at least this much of it, else it covers the field instead.
const scrollableRoom = 200;

export function anchorVisible(button: HTMLElement, rect = button.getBoundingClientRect()) {
  // Intersect the trigger with its clipping ancestors and the viewport. A
  // partially visible trigger still owns its list, a fully scrolled-away one doesn't.
  if (!rect.width || !rect.height) return true;
  if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= window.innerWidth || rect.top >= window.innerHeight) return false;
  for (let parent = button.parentElement; parent; parent = parent.parentElement) {
    // A calendar in the top layer escapes the table or dialog that owns its field.
    if (parent.matches(".ui-date-calendar[popover]")) break;
    const style = getComputedStyle(parent);
    // An ancestor without a box of its own (`display: contents`) clips nothing, whatever its overflow says.
    if (style.display === "contents") continue;
    const bounds = parent.getBoundingClientRect();
    if (!bounds.width && !bounds.height) continue;
    const clips = (overflow: string) => /^(auto|scroll|hidden|clip)$/.test(overflow);
    if (clips(style.overflowX || style.overflow) && (rect.right <= bounds.left || rect.left >= bounds.right)) return false;
    if (clips(style.overflowY || style.overflow) && (rect.bottom <= bounds.top || rect.top >= bounds.bottom)) return false;
  }
  return true;
}

export function nearestScrollport(button: HTMLElement) {
  for (let parent = button.parentElement; parent; parent = parent.parentElement) {
    // The content pane may scroll, but its frame and the document must stay put.
    if (parent.matches("html, body, .app-layout, .app-workspace, .ui-date-calendar[popover]") || parent === document.scrollingElement) break;
    if (/^(auto|scroll)$/.test(getComputedStyle(parent).overflowY) && parent.scrollHeight > parent.clientHeight) return parent;
  }
  return null;
}

function labelTop(button: HTMLButtonElement | HTMLInputElement, top: number, left: number, right: number) {
  const labels: HTMLElement[] = Array.from(button.labels ?? []);
  for (const id of button.getAttribute("aria-labelledby")?.split(/\s+/) ?? []) {
    const label = document.getElementById(id);
    if (label) labels.push(label);
  }
  const fieldset = button.closest("fieldset");
  // In a grouped search, the legend is also the caption above the search input.
  // Other fieldsets can contain several independently labelled fields.
  const legend = fieldset?.querySelector<HTMLElement>(":scope > legend");
  if (legend && (!labels.length || fieldset?.classList.contains("search-choice"))) labels.push(legend);
  for (const label of labels) {
    const box = label.getBoundingClientRect();
    if (box.height && box.right > left && box.left < right) top = Math.min(top, box.top);
  }
  return top;
}

export function scrollActiveRow(list: HTMLElement, top: number, bottom: number) {
  const row = list.querySelector('[data-active="true"]');
  if (!row) return;
  const target = row.getBoundingClientRect();
  if (target.top < top) list.scrollTop += target.top - top;
  // A row taller than the list shows its start.
  else if (target.bottom > bottom) list.scrollTop += Math.min(target.bottom - bottom, target.top - top);
}

export function matchFieldSurface(field: HTMLElement, popup: HTMLElement) {
  const fieldStyle = getComputedStyle(field);
  for (const property of ["fontFamily", "fontSize", "lineHeight", "borderRadius", "borderColor"] as const) {
    popup.style[property] = fieldStyle[property];
  }
  return fieldStyle;
}

export function placePopup(button: HTMLButtonElement | HTMLInputElement, list: HTMLElement,
  { width: desiredWidth, overflow, initial = false }: { width: number; overflow: "scroll" | "clamp"; initial?: boolean }) {
  const rect = button.getBoundingClientRect();
  if (!anchorVisible(button, rect)) return false;
  const fieldStyle = matchFieldSurface(button, list);
  if (overflow === "scroll") {
    list.style.setProperty("--select-padding-start", fieldStyle.paddingInlineStart);
    list.style.setProperty("--select-padding-end", fieldStyle.paddingInlineEnd);
  }
  // Popovers are in the top layer; the dialog's scroll box does not clip them.
  // Include the visual viewport, which can be smaller with a mobile keyboard.
  const viewport = window.visualViewport;
  const viewLeft = (viewport?.offsetLeft ?? 0) + 8;
  const viewRight = (viewport?.offsetLeft ?? 0) + (viewport?.width ?? window.innerWidth) - 8;
  // Outside a dialog a popup stays below the app header, which sits above the scrolling content.
  const shell = button.closest("dialog, [role=dialog], [role=alertdialog]") ? null : document.querySelector(".app-main");
  const viewTop = Math.max((viewport?.offsetTop ?? 0) + 8, (shell?.getBoundingClientRect().top ?? 0) + 8);
  const viewBottom = (viewport?.offsetTop ?? 0) + (viewport?.height ?? window.innerHeight) - 8;
  if (rect.width && rect.height && (rect.right < viewLeft - 8 || rect.left > viewRight + 8 || rect.bottom < viewTop - 8 || rect.top > viewBottom + 8)) return false;
  const room = Math.max(0, viewRight - viewLeft);
  const width = Math.min(desiredWidth, room);
  const left = rect.left + width > viewRight ? rect.right - width : rect.left;
  const listLeft = Math.max(viewLeft, Math.min(left, viewRight - width));
  list.style.width = `${width}px`;
  list.style.left = `${listLeft}px`;
  if (overflow === "clamp") {
    list.style.maxHeight = `${Math.max(0, viewBottom - viewTop)}px`;
    const height = list.getBoundingClientRect().height;
    // Opened upwards it ends above the caption of the field, not just above the field.
    const anchor = Math.min(viewBottom, labelTop(button, rect.top, listLeft, listLeft + width));
    const below = viewBottom - rect.bottom - listGap;
    const above = anchor - listGap - viewTop;
    const flip = height > below && above > below;
    // Where neither side holds it, it scrolls inside the one it opens to.
    const room = flip ? above : below;
    const shown = height > room && room >= scrollableRoom ? room : height;
    if (shown < height) list.style.maxHeight = `${shown}px`;
    const top = flip ? anchor - listGap - shown : rect.bottom + listGap;
    list.style.top = `${Math.max(viewTop, Math.min(top, viewBottom - shown))}px`;
    return true;
  }
  const scrollTop = list.scrollTop;
  list.style.maxHeight = "20rem";
  const bounds = list.getBoundingClientRect();
  const below = Math.max(0, viewBottom - rect.bottom - listGap);
  // Include wrapped names, group headings and both borders in the five-row budget.
  const fifth = bounds.height > below && list.querySelectorAll('[role="option"]')[4];
  const required = fifth
    ? fifth.getBoundingClientRect().bottom - bounds.top + list.scrollTop + list.clientTop
    : bounds.height;
  const anchor = required > below ? labelTop(button, rect.top, listLeft, listLeft + width) : rect.top;
  const above = Math.max(0, Math.min(viewBottom, anchor) - listGap - viewTop);
  const flip = required > below && above > below;
  const available = flip ? above : below;
  const listStyle = getComputedStyle(list);
  const padding = (parseFloat(listStyle.paddingTop) || 0) + (parseFloat(listStyle.paddingBottom) || 0);
  const rowSpace = available - 2 * list.clientTop - padding;
  // A long label can make a row taller than the list ever gets. No placement shows such a row whole: it scrolls inside
  // the list and must not keep the list shut.
  const tallest = bounds.height - 2 * list.clientTop - padding;
  if (available <= 0 || !Array.from(list.querySelectorAll('.ui-select-option, .ui-select-empty'))
    .some(row => Math.min(row.getBoundingClientRect().height, tallest) <= rowSpace)) return false;
  list.style.maxHeight = `min(20rem, ${available}px)`;
  list.style.top = `${flip ? Math.min(viewBottom, anchor) - listGap - list.getBoundingClientRect().height : Math.max(viewTop, rect.bottom + listGap)}px`;
  list.scrollTop = scrollTop;
  if (initial) {
    // Measure the rows in the initial scrollport, including the active choice
    // when it is below the first screen of options.
    const placed = list.getBoundingClientRect();
    const top = placed.top + list.clientTop + (parseFloat(listStyle.paddingTop) || 0);
    const bottom = top + Math.min(rowSpace, (placed.height || available) - 2 * list.clientTop - padding);
    scrollActiveRow(list, top, bottom);
    for (const row of Array.from(list.querySelectorAll('.ui-select-option, .ui-select-empty'))) {
      const target = row.getBoundingClientRect();
      if ((row.getAttribute("data-active") === "true" || target.bottom > top && target.top < bottom)
          && target.height > bottom - top && target.height <= tallest) return false;
    }
  }
  return true;
}

export function positionWithRetry(trigger: HTMLElement, popup: HTMLElement, place: (initial: boolean) => boolean, scrollTrigger?: boolean) {
  let fits = place(true);
  const scrollport = !fits && scrollTrigger ? nearestScrollport(trigger) : null;
  if (scrollport) {
    const bounds = scrollport.getBoundingClientRect();
    const style = getComputedStyle(scrollport);
    const viewport = window.visualViewport;
    const viewTop = viewport?.offsetTop ?? 0;
    const scrollportTop = bounds.top + scrollport.clientTop;
    const top = Math.max(viewTop, scrollportTop + (parseFloat(style.scrollPaddingTop) || 0));
    const bottom = Math.min(viewTop + (viewport?.height ?? window.innerHeight),
      scrollportTop + scrollport.clientHeight - (parseFloat(style.scrollPaddingBottom) || 0));
    // Try the center, then each edge of this scrollport only. A shallow
    // viewport may leave too little room for a list even after centering.
    if (bottom > top) for (const alignment of [0.5, 0, 1]) {
      const rect = trigger.getBoundingClientRect();
      const target = top + (bottom - top - rect.height) * alignment;
      scrollport.scrollTop += rect.top - target;
      popup.scrollTop = 0;
      fits = place(true);
      if (fits) break;
    }
  }
  return fits;
}

/** Track a popup while it is mounted. Initial placement may retry within a scrollport. */
export function useAnchoredPopup(open: boolean, anchor: RefObject<HTMLElement | null>,
  popupRef: RefObject<HTMLElement | null>, wrapper: RefObject<HTMLElement | null>,
  { place, start, close }: {
    place: () => boolean;
    start: () => boolean;
    close: () => void;
  }) {
  useLayoutEffect(() => {
    const trigger = anchor.current;
    const popup = popupRef.current;
    if (!open || !trigger || !popup) return;
    if (typeof popup.showPopover === "function") popup.showPopover();
    const hide = () => { if (typeof popup.hidePopover === "function") popup.hidePopover(); };
    if (!start()) return hide;
    const update = () => { if (!place()) close(); };
    const onScroll = (event: Event) => { if (event.target !== popup) update(); };
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) {
        close();
        if (!(event.target instanceof Element && event.target.closest("button, a[href], input, select, textarea, [tabindex]"))) {
          event.preventDefault();
          trigger.focus({ preventScroll: true });
        }
      }
    };
    document.addEventListener("pointerdown", outside, true);
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", update);
    const viewport = window.visualViewport;
    viewport?.addEventListener("scroll", update);
    viewport?.addEventListener("resize", update);
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(update) : null;
    observer?.observe(trigger);
    observer?.observe(popup);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", update);
      viewport?.removeEventListener("scroll", update);
      viewport?.removeEventListener("resize", update);
      observer?.disconnect();
      hide();
    };
  // The callbacks read element refs and opening state; restarting would reopen an already placed popup.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
}
