import {
  forwardRef, useCallback, useId, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState,
  type ComponentPropsWithoutRef, type KeyboardEvent, type PointerEvent as ReactPointerEvent,
} from "react";
import { Check, ChevronDown } from "lucide-react";
import "./select.css";
import { placePopup, positionWithRetry, scrollActiveRow, useAnchoredPopup } from "./popup";
import { firstInvalid, implicitLabelText } from "./form-control";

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

function positionList(button: HTMLButtonElement, list: HTMLElement, initial = false) {
  const rect = button.getBoundingClientRect();
  const phoneFilter = window.innerWidth < 768 && button.parentElement?.classList.contains("compact-filter");
  return placePopup(button, list, { width: phoneFilter ? rect.width : Math.max(rect.width, 200), overflow: "scroll", initial });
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
      setImplicitLabel(implicitLabelText(labels, wrapper.current));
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

  useAnchoredPopup(open, button, list, wrapper, {
    start: () => {
      const request = opening.current;
      opening.current = {};
      const trigger = button.current!;
      const popup = list.current!;
      const fits = positionWithRetry(trigger, popup, initial => positionList(trigger, popup, initial), request.scrollTrigger);
      if (!fits) {
        if (request.fallback) {
          setAnnounceSelection(true);
          request.fallback();
        } else close();
      }
      listPlaced.current = fits;
      return fits;
    },
    place: () => !!refreshPress() || positionList(button.current!, list.current!),
    close,
  });

  useLayoutEffect(() => {
    if (!open || !list.current || !button.current || !listPlaced.current) return;
    const popup = list.current;
    if (pressedOption.current !== null) return;
    // Pointer-driven activation neither moves nor closes the list under the
    // pointer, even if late content pushed the trigger away; only keyboard
    // navigation places it again and scrolls the active row into view.
    if (listPointer.current?.ownsHighlight) return;
    if (!positionList(button.current, popup)) { close(); return; }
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
      <span>{option.label}</span>{enabled.length > 0 && <Check size="1em" aria-hidden="true" />}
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
