import {
  forwardRef, useCallback, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState,
  type ComponentPropsWithoutRef, type KeyboardEvent, type PointerEvent as ReactPointerEvent,
} from "react";
import { Check, ChevronDown } from "lucide-react";
import "./select.css";

type CarrierProps = Pick<ComponentPropsWithoutRef<"select">,
  "name" | "form" | "value" | "defaultValue" | "autoComplete" | "required" | "onChange" | "onInput" | "onInvalid">;
type SelectProps = Omit<ComponentPropsWithoutRef<"button">, keyof CarrierProps | "type"> & CarrierProps;

function fold(text: string) {
  return text.toLocaleLowerCase("de").normalize("NFD").replace(/\p{M}/gu, "");
}

function readOptions(select: HTMLSelectElement) {
  return Array.from(select.options, option => {
    const group = option.parentElement instanceof HTMLOptGroupElement ? option.parentElement : null;
    return {
      index: option.index,
      label: option.label,
      value: option.value,
      disabled: option.disabled || !!group?.disabled,
      group: group ? Array.from(select.children).indexOf(group) : -1,
      groupLabel: group?.label,
    };
  });
}

const listGap = 8;
const narrowListMin = 200;

function triggerVisible(button: HTMLButtonElement, rect: DOMRect) {
  // Intersect the trigger with its clipping ancestors and the viewport. A
  // partially visible trigger still owns its list, a fully scrolled-away one doesn't.
  if (!rect.width || !rect.height) return true;
  if (rect.right <= 0 || rect.bottom <= 0 || rect.left >= window.innerWidth || rect.top >= window.innerHeight) return false;
  for (let parent = button.parentElement; parent; parent = parent.parentElement) {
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

function nearestScrollport(button: HTMLButtonElement) {
  for (let parent = button.parentElement; parent; parent = parent.parentElement) {
    // The content pane may scroll, but its frame and the document must stay put.
    if (parent.matches("html, body, .app-layout, .app-workspace") || parent === document.scrollingElement) break;
    if (/^(auto|scroll)$/.test(getComputedStyle(parent).overflowY) && parent.scrollHeight > parent.clientHeight) return parent;
  }
  return null;
}

function labelTop(button: HTMLButtonElement, top: number, left: number, right: number) {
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

function scrollActiveRow(list: HTMLElement, top: number, bottom: number) {
  const row = list.querySelector('[data-active="true"]');
  if (!row) return;
  const target = row.getBoundingClientRect();
  if (target.top < top) list.scrollTop += target.top - top;
  else if (target.bottom > bottom) list.scrollTop += target.bottom - bottom;
}

function positionList(button: HTMLButtonElement, list: HTMLElement, initial = false) {
  const rect = button.getBoundingClientRect();
  if (!triggerVisible(button, rect)) return false;
  const fieldStyle = getComputedStyle(button);
  list.style.fontFamily = fieldStyle.fontFamily;
  list.style.fontSize = fieldStyle.fontSize;
  list.style.lineHeight = fieldStyle.lineHeight;
  list.style.borderRadius = fieldStyle.borderRadius;
  list.style.borderColor = fieldStyle.borderColor;
  list.style.setProperty("--select-padding-start", fieldStyle.paddingInlineStart);
  list.style.setProperty("--select-padding-end", fieldStyle.paddingInlineEnd);
  // Popovers are in the top layer; the dialog's scroll box does not clip them.
  // Include the visual viewport, which can be smaller with a mobile keyboard.
  const viewport = window.visualViewport;
  const viewLeft = (viewport?.offsetLeft ?? 0) + 8;
  const viewRight = (viewport?.offsetLeft ?? 0) + (viewport?.width ?? window.innerWidth) - 8;
  const viewTop = (viewport?.offsetTop ?? 0) + 8;
  const viewBottom = (viewport?.offsetTop ?? 0) + (viewport?.height ?? window.innerHeight) - 8;
  if (rect.width && rect.height && (rect.right < viewLeft - 8 || rect.left > viewRight + 8 || rect.bottom < viewTop - 8 || rect.top > viewBottom + 8)) return false;
  const room = Math.max(0, viewRight - viewLeft);
  const phoneFilter = window.innerWidth < 768 && button.parentElement?.classList.contains("compact-filter");
  const width = Math.min(phoneFilter ? rect.width : Math.max(rect.width, narrowListMin), room);
  const left = rect.left + width > viewRight ? rect.right - width : rect.left;
  const listLeft = Math.max(viewLeft, Math.min(left, viewRight - width));
  list.style.width = `${width}px`;
  list.style.left = `${listLeft}px`;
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
  if (available <= 0 || !Array.from(list.querySelectorAll('.ui-select-option, .ui-select-empty'))
    .some(row => row.getBoundingClientRect().height <= rowSpace)) return false;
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
          && target.height > bottom - top) return false;
    }
  }
  return true;
}

function firstInvalid(select: HTMLSelectElement) {
  return !select.form || Array.from(select.form.elements).find(control =>
    "willValidate" in control && control.willValidate && "validity" in control
    && !(control.validity as ValidityState).valid) === select;
}

function suppressTouchClick() {
  // The list disappears on pointerup. A browser can then send compatibility
  // mouse events to the control beneath it, including a focus-changing mousedown.
  // Keep this capture guard alive even if choosing unmounts the Select.
  const stop = (event: MouseEvent) => {
    if (event.type === "click" && event.detail === 0) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.type === "click") cleanup();
  };
  const cleanup = () => {
    window.clearTimeout(timeout);
    window.removeEventListener("pointerdown", cleanup, true);
    window.removeEventListener("mousedown", stop, true);
    window.removeEventListener("mouseup", stop, true);
    window.removeEventListener("click", stop, true);
  };
  const timeout = window.setTimeout(cleanup, 500);
  window.addEventListener("pointerdown", cleanup, true);
  window.addEventListener("mousedown", stop, true);
  window.addEventListener("mouseup", stop, true);
  window.addEventListener("click", stop, true);
}

function boundsChanged(element: HTMLElement, before: DOMRect) {
  const after = element.getBoundingClientRect();
  return Math.abs(before.x - after.x) > 0.5 || Math.abs(before.y - after.y) > 0.5
    || Math.abs(before.width - after.width) > 0.5 || Math.abs(before.height - after.height) > 0.5;
}

export const Select = forwardRef<HTMLButtonElement, SelectProps>(function Select({
  id, className, style, children, disabled, required, tabIndex, title,
  "aria-label": ariaLabel, "aria-labelledby": labelledBy, "aria-describedby": describedBy,
  "aria-invalid": ariaInvalid, name, form, value, defaultValue, autoComplete, onChange, onInput, onInvalid,
  onFocus, onBlur, onKeyDown, onClick, ...props
}, ref) {
  const uid = useId();
  const button = useRef<HTMLButtonElement>(null);
  const carrier = useRef<HTMLSelectElement>(null);
  const wrapper = useRef<HTMLSpanElement>(null);
  const list = useRef<HTMLSpanElement>(null);
  const listPlaced = useRef(false);
  const [snapshot, setSnapshot] = useState({ options: [] as ReturnType<typeof readOptions>, selected: -1, label: "", valid: true });
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [announceSelection, setAnnounceSelection] = useState(false);
  const opening = useRef<{ fallback?: () => void; scrollTrigger?: boolean }>({});
  const [invalid, setInvalid] = useState(false);
  const [implicitLabel, setImplicitLabel] = useState<string>();
  const search = useRef({ text: "", time: 0 });
  const pointer = useRef<"mouse" | "touch" | null>(null);
  const pressedOption = useRef<{
    index: number; pointerId: number; touch: boolean; moved: boolean; scrollTop: number;
    row: HTMLElement; rowBounds: DOMRect; anchorBounds: DOMRect;
  } | null>(null);
  const listPointer = useRef<{ x: number; y: number; ownsHighlight: boolean } | null>(null);
  const labelClick = useRef(false);
  const invalidFocusTimer = useRef<number>(0);

  useImperativeHandle(ref, () => button.current!, []);

  // Read the committed DOM, including the browser's selection for an unknown value
  // and React's restoration of a rejected controlled change.
  const sync = useCallback(() => {
    const select = carrier.current;
    if (!select) return;
    const next = {
      options: readOptions(select), selected: select.selectedIndex,
      label: select.options[select.selectedIndex]?.label ?? "", valid: select.validity.valid,
    };
    setSnapshot(previous => previous.selected === next.selected && previous.label === next.label
      && previous.valid === next.valid && previous.options.length === next.options.length
      && previous.options.every((option, i) => {
        const other = next.options[i];
        return option.label === other.label && option.value === other.value && option.disabled === other.disabled
          && option.group === other.group && option.groupLabel === other.groupLabel;
      }) ? previous : next);
    if (next.valid) setInvalid(false);
  }, []);

  useLayoutEffect(sync, [sync, children, value, defaultValue, required, disabled, open, snapshot.selected]);

  useLayoutEffect(() => {
    if (!carrier.current) return;
    const observer = new MutationObserver(sync);
    observer.observe(carrier.current, { childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["value", "label", "disabled", "selected"] });
    return () => observer.disconnect();
  }, [sync]);

  useLayoutEffect(() => {
    const form = carrier.current?.form;
    if (!form) return;
    let timeout = 0;
    const reset = (event: Event) => {
      window.clearTimeout(timeout);
      // A real reset button can drain microtasks before the reset default action.
      timeout = window.setTimeout(() => {
        if (event.defaultPrevented) return;
        sync();
        setInvalid(false);
        close();
      }, 0);
    };
    form.addEventListener("reset", reset);
    return () => {
      form.removeEventListener("reset", reset);
      window.clearTimeout(timeout);
    };
  }, [sync, form]);

  useLayoutEffect(() => () => window.clearTimeout(invalidFocusTimer.current), []);

  useLayoutEffect(() => {
    // An implicit wrapping label also contains the open list and the validation
    // message. Exclude the component itself from its accessible name.
    const labels = button.current?.labels;
    if (labels?.length && !ariaLabel && !labelledBy) {
      function labelText(node: Node): string {
        if (node === wrapper.current || (node instanceof Element && node.getAttribute("aria-hidden") === "true")) return "";
        if (!node.contains(wrapper.current)) return node.textContent ?? "";
        return Array.from(node.childNodes, labelText).join("");
      }
      setImplicitLabel(Array.from(labels, labelText).join(" ").trim());
    }
  }, [children, ariaLabel, labelledBy, id]);

  useLayoutEffect(() => {
    const labels = Array.from(button.current?.labels ?? []);
    let timeout = 0;
    const markLabelClick = (event: MouseEvent) => {
      if (!(event.target instanceof Node) || wrapper.current?.contains(event.target)) return;
      labelClick.current = true;
      window.clearTimeout(timeout);
      timeout = window.setTimeout(() => { labelClick.current = false; }, 0);
    };
    labels.forEach(label => label.addEventListener("click", markLabelClick, true));
    return () => {
      labels.forEach(label => label.removeEventListener("click", markLabelClick, true));
      window.clearTimeout(timeout);
    };
  }, [id, children]);

  function close() {
    search.current = { text: "", time: 0 };
    listPointer.current = null;
    pressedOption.current = null;
    setOpen(false);
  }

  function choose(index: number) {
    const select = carrier.current;
    close();
    const choice = snapshot.options[index];
    const option = select?.options[index];
    if (!select || !choice || choice.disabled || !option || select.matches(":disabled") || option.matches(":disabled")
        || option.value !== choice.value || option.label !== choice.label) return;
    if (select.selectedIndex !== index) {
      select.selectedIndex = index;
      select.dispatchEvent(new Event("input", { bubbles: true }));
      select.dispatchEvent(new Event("change", { bubbles: true }));
      sync();
    }
  }

  const enabled = useMemo(() => snapshot.options.filter(option => !option.disabled).map(option => option.index),
    [snapshot.options]);
  const first = enabled[0] ?? -1;
  const last = enabled.at(-1) ?? -1;
  const current = enabled.includes(snapshot.selected) ? snapshot.selected : first;

  useLayoutEffect(() => {
    if (open && !enabled.includes(active)) {
      setActive(enabled.find(index => index >= active) ?? last);
    }
  }, [open, enabled, active, last]);

  function show(index = current, request: typeof opening.current = {}) {
    if (button.current?.matches(":disabled")) return;
    if (!open) {
      opening.current = request;
      setAnnounceSelection(false);
    }
    setActive(index);
    setOpen(true);
  }

  function pointerRow(target: Element | null) {
    const row = target?.closest<HTMLElement>('[role="option"]');
    if (!row || !list.current?.contains(row) || row.getAttribute("aria-disabled") === "true") return null;
    return row;
  }

  function activatePointerRow(target: Element | null) {
    const row = pointerRow(target);
    if (row) setActive(Number(row.dataset.index));
  }

  function refreshPress() {
    const press = pressedOption.current;
    if (!press || !list.current || !button.current) return press;
    const scrolled = list.current.scrollTop !== press.scrollTop;
    if (press.touch && scrolled) {
      pressedOption.current = null;
      return null;
    }
    if (!press.moved && (scrolled || boundsChanged(button.current, press.anchorBounds)
      || boundsChanged(press.row, press.rowBounds))) {
      press.moved = true;
      setActive(press.index);
    }
    return press;
  }

  useLayoutEffect(() => {
    if (!open || !list.current || !button.current) return;
    const popup = list.current;
    const trigger = button.current;
    if (typeof popup.showPopover === "function") popup.showPopover();
    const request = opening.current;
    opening.current = {};
    let fits = positionList(trigger, popup, true);
    const scrollport = !fits && request.scrollTrigger ? nearestScrollport(trigger) : null;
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
        fits = positionList(trigger, popup, true);
        if (fits) break;
      }
    }
    if (!fits) {
      if (request.fallback) {
        setAnnounceSelection(true);
        request.fallback();
      } else close();
      return () => { if (typeof popup.hidePopover === "function") popup.hidePopover(); };
    }
    listPlaced.current = true;
    const update = () => { if (!refreshPress() && !positionList(trigger, popup)) close(); };
    const onScroll = (event: Event) => { if (event.target !== popup) update(); };
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.current?.contains(event.target)) {
        close();
        // Keep focus on the combobox when pressing a non-focusable surface.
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
      listPlaced.current = false;
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", update);
      viewport?.removeEventListener("scroll", update);
      viewport?.removeEventListener("resize", update);
      observer?.disconnect();
      if (typeof popup.hidePopover === "function") popup.hidePopover();
    };
  }, [open]);

  useLayoutEffect(() => {
    if (!open || !list.current || !button.current || !listPlaced.current) return;
    const popup = list.current;
    if (pressedOption.current !== null) return;
    if (!positionList(button.current, popup)) { close(); return; }
    // Pointer-driven activation follows scrolling; only keyboard navigation
    // should scroll the active row into view.
    if (listPointer.current?.ownsHighlight) return;
    const bounds = popup.getBoundingClientRect();
    scrollActiveRow(popup, bounds.top + popup.clientTop, bounds.bottom - popup.clientTop);
  }, [open, active, snapshot.options]);

  function handleKey(event: KeyboardEvent<HTMLButtonElement>) {
    if (event.currentTarget.matches(":disabled")) return;
    const index = enabled.indexOf(active);
    const move = (offset: number) => enabled[Math.max(0, Math.min(enabled.length - 1, index + offset))] ?? -1;
    switch (event.key) {
      case "Escape":
        if (!open) return;
        event.stopPropagation();
        close();
        break;
      case "Tab":
        if (open) choose(active);
        return;
      case "Enter":
      case " ":
        if (open) choose(active);
        else show(current, { scrollTrigger: true });
        break;
      case "ArrowDown":
        if (open && !event.altKey) setActive(move(1));
        else if (!open) show(current, event.altKey ? {} : { fallback: () => choose(enabled.find(choice => choice > snapshot.selected) ?? last) });
        break;
      case "ArrowUp":
        if (open && event.altKey) choose(active);
        else if (open) setActive(move(-1));
        else show(first, { fallback: () => choose(enabled.findLast(choice => choice < snapshot.selected) ?? first) });
        break;
      case "Home":
        show(first, { fallback: () => choose(first) });
        break;
      case "End":
        show(last, { fallback: () => choose(last) });
        break;
      case "PageUp":
        if (open) setActive(move(-10));
        else show(first, { fallback: () => choose(first) });
        break;
      case "PageDown":
        if (open) setActive(move(10));
        else show(last, { fallback: () => choose(last) });
        break;
      default: {
        if (event.key.length !== 1 || event.ctrlKey || event.metaKey || event.altKey) return;
        const letter = fold(event.key);
        const now = Date.now();
        const previous = now - search.current.time <= 500 ? search.current.text : "";
        const repeated = previous === letter;
        const text = repeated ? letter : previous + letter;
        search.current = { text, time: now };
        const start = enabled.indexOf(open ? active : current);
        const offset = repeated || !previous ? 1 : 0;
        const order = enabled.slice(Math.max(0, start + offset)).concat(enabled.slice(0, Math.max(0, start + offset)));
        const match = order.find(i => fold(snapshot.options[i].label).startsWith(text));
        show(match ?? (open ? active : current), match === undefined ? {} : { fallback: () => {
          choose(match);
          search.current = { text, time: now };
        } });
        break;
      }
    }
    if (listPointer.current) listPointer.current.ownsHighlight = false;
    event.preventDefault();
  }

  function pressInside(event: ReactPointerEvent<HTMLElement>) {
    // Touch and pen implicitly capture the pointer; leaving the box may not
    // dispatch pointerleave until after release.
    if (event.pointerType === "mouse") return true;
    const bounds = event.currentTarget.getBoundingClientRect();
    return event.clientX >= bounds.left && event.clientX <= bounds.right
      && event.clientY >= bounds.top && event.clientY <= bounds.bottom;
  }

  function renderOption(option: (typeof snapshot.options)[number]) {
    const selected = snapshot.selected === option.index;
    return <span key={option.index} id={`${uid}-option-${option.index}`} role="option" aria-selected={selected}
      aria-disabled={option.disabled || undefined} data-active={active === option.index} data-index={option.index}
      className="ui-select-option" onPointerDown={event => {
        if (event.button !== 0 || option.disabled || pressedOption.current !== null) return;
        pressedOption.current = {
          index: option.index, pointerId: event.pointerId, touch: event.pointerType !== "mouse",
          moved: false, scrollTop: list.current!.scrollTop,
          row: event.currentTarget, rowBounds: event.currentTarget.getBoundingClientRect(),
          anchorBounds: button.current!.getBoundingClientRect(),
        };
        setActive(option.index);
        if (event.pointerType === "mouse") {
          event.preventDefault();
          listPointer.current = { x: event.clientX, y: event.clientY, ownsHighlight: true };
        } else listPointer.current = null;
      }} onClick={event => {
        event.preventDefault();
        // Scripted and assistive-technology clicks have no pointer press.
        if (event.detail === 0 && !option.disabled) {
          button.current?.focus({ preventScroll: true });
          choose(option.index);
        }
      }}>
      <span>{option.label}</span><Check size="1em" aria-hidden="true" />
    </span>;
  }

  const description = [describedBy, invalid && `${uid}-error`].filter(Boolean).join(" ") || undefined;

  return <span ref={wrapper} className={`ui-select ${className ?? ""}`} style={style}>
    <button {...props} ref={button} id={id} type="button" className="ui-select-trigger" role="combobox"
      aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? `${uid}-list` : undefined}
      aria-activedescendant={open && active >= 0 ? `${uid}-option-${active}` : undefined}
      aria-label={ariaLabel ?? implicitLabel} aria-labelledby={labelledBy} aria-describedby={description}
      aria-required={required || props["aria-required"]} aria-invalid={invalid || ariaInvalid} disabled={disabled} tabIndex={tabIndex} title={title}
      onFocus={onFocus} onKeyDown={event => {
        // Radix cancels dialog dismissal in capture. Give the caller a separate
        // cancellation decision for the list without changing the native event.
        const key: typeof event = open && event.key === "Escape" && event.defaultPrevented
          && event.currentTarget.closest("[role=dialog]")
          ? Object.assign(Object.create(event), { defaultPrevented: false, isDefaultPrevented: () => false })
          : event;
        onKeyDown?.(key);
        if (!key.defaultPrevented) handleKey(event);
      }} onPointerDown={event => {
        props.onPointerDown?.(event);
        if (event.defaultPrevented || event.button !== 0 || event.currentTarget.matches(":disabled")) return;
        pointer.current = event.pointerType === "touch" || event.pointerType === "pen" ? "touch" : "mouse";
        if (pointer.current === "mouse") {
          event.preventDefault();
          event.currentTarget.focus({ preventScroll: true });
          if (open) close();
          else show(current, { scrollTrigger: true });
        }
      }} onPointerCancel={event => { pointer.current = null; props.onPointerCancel?.(event); }} onClick={event => {
        onClick?.(event);
        // Mouse presses already toggle the list. A forwarded label activation
        // only focuses; a direct synthetic click (e.g. assistive technology)
        // and a touch tap toggle on click.
        if (!event.defaultPrevented && !labelClick.current && (pointer.current !== "mouse" || event.detail === 0)) {
          if (open) close();
          else show(current, { scrollTrigger: true });
        }
        labelClick.current = false;
        pointer.current = null;
        event.currentTarget.focus({ preventScroll: true });
      }} onBlur={event => { onBlur?.(event); if (open) close(); }}>
      <span className="ui-select-value" title={snapshot.label}>{snapshot.label}</span>
      <ChevronDown size="1em" className="ui-select-arrow" aria-hidden="true" />
    </button>
    {/* The carrier owns form association, values, constraints and native input/change/invalid events. */}
    <select className="ui-select-carrier" ref={carrier} name={name} form={form} value={value} defaultValue={defaultValue} autoComplete={autoComplete} onInput={onInput} aria-hidden="true" tabIndex={-1}
      disabled={disabled} required={required} onChange={event => { onChange?.(event); sync(); }}
      onInvalid={event => {
        onInvalid?.(event);
        if (!event.defaultPrevented) {
          event.preventDefault();
          setInvalid(true);
          if (firstInvalid(event.currentTarget)) {
            button.current?.focus();
            // Native validation may focus a later uncancelled native field.
            // Restore DOM-order focus after the validation task completes.
            window.clearTimeout(invalidFocusTimer.current);
            invalidFocusTimer.current = window.setTimeout(() => {
              if (carrier.current && firstInvalid(carrier.current) && !carrier.current.validity.valid) button.current?.focus();
            }, 0);
          }
        }
      }}>{children}</select>
    {open && <span ref={list} id={`${uid}-list`} role="listbox" popover={typeof HTMLElement.prototype.showPopover === "function" ? "manual" : undefined}
      aria-label={ariaLabel ?? implicitLabel} aria-labelledby={labelledBy} className="ui-select-list"
      onPointerMove={event => {
        const press = refreshPress();
        if (press) {
          if (press.pointerId !== event.pointerId) return;
          if (!pressInside(event)) {
            pressedOption.current = null;
            return;
          }
          if (press.moved) return;
          if (press.touch) {
            activatePointerRow(document.elementFromPoint(event.clientX, event.clientY));
            return;
          }
        }
        if (event.pointerType === "touch") { listPointer.current = null; return; }
        const { clientX: x, clientY: y } = event;
        const previous = listPointer.current;
        if (previous?.x === x && previous.y === y) return;
        listPointer.current = { x, y, ownsHighlight: true };
        if (event.target instanceof Element) activatePointerRow(event.target);
      }} onPointerLeave={event => {
        listPointer.current = null;
        if (pressedOption.current?.pointerId === event.pointerId) pressedOption.current = null;
      }} onPointerCancel={event => {
        if (pressedOption.current?.pointerId === event.pointerId) pressedOption.current = null;
      }} onPointerUp={event => {
        const press = refreshPress();
        if (!press || press.pointerId !== event.pointerId) return;
        pressedOption.current = null;
        if (event.button === 0 && pressInside(event)) {
          // Captured touch/pen releases target the pressed row even if the
          // pointer has moved to another row. Use the actual hit for selection.
          const target = press.touch ? document.elementFromPoint(event.clientX, event.clientY)
            : event.target instanceof Element ? event.target : null;
          const row = pointerRow(target);
          const index = press.moved ? press.index : row ? Number(row.dataset.index) : null;
          if (index === null) return;
          if (press.touch) suppressTouchClick();
          button.current?.focus({ preventScroll: true });
          choose(index);
        }
      }} onWheel={event => {
        listPointer.current = { x: event.clientX, y: event.clientY, ownsHighlight: true };
      }} onPointerDown={event => {
        if (event.pointerType === "mouse") {
          listPointer.current = { x: event.clientX, y: event.clientY, ownsHighlight: true };
        }
      }} onScroll={() => {
        const press = refreshPress();
        if (press?.moved) return;
        const coordinates = listPointer.current;
        if (coordinates?.ownsHighlight) activatePointerRow(document.elementFromPoint(coordinates.x, coordinates.y));
      }} onMouseDown={event => event.preventDefault()} onClick={event => event.preventDefault()}>
      {snapshot.options.map((option, index) => {
        if (option.group === -1) return renderOption(option);
        if (snapshot.options[index - 1]?.group === option.group) return null;
        return <span key={option.group} role="group" aria-label={option.groupLabel} className="ui-select-group">
          <span aria-hidden="true" className="ui-select-group-label">{option.groupLabel}</span>
          {snapshot.options.filter(row => row.group === option.group).map(renderOption)}
        </span>;
      })}
      {!snapshot.options.length && <span className="ui-select-empty">Keine Einträge</span>}
    </span>}
    <span className="sr-only" aria-live="polite" aria-atomic="true">{announceSelection ? snapshot.label : ""}</span>
    {invalid && <span id={`${uid}-error`} role="alert" className="error-text">Bitte wählen Sie einen Eintrag aus.</span>}
  </span>;
});
