import {
  forwardRef, useCallback, useId, useImperativeHandle, useLayoutEffect, useRef, useState,
  type ComponentPropsWithoutRef, type KeyboardEvent,
} from "react";
import { Check, ChevronDown } from "lucide-react";
import "./select.css";

type SelectProps = Omit<ComponentPropsWithoutRef<"select">, "multiple" | "size">;

function fold(text: string) {
  return text.toLocaleLowerCase("de").normalize("NFD").replace(/\p{M}/gu, "");
}

function readOptions(select: HTMLSelectElement) {
  return Array.from(select.options, option => {
    const group = option.parentElement instanceof HTMLOptGroupElement ? option.parentElement : null;
    return {
      index: option.index,
      label: option.label,
      disabled: option.disabled || !!group?.disabled,
      group: group ? Array.from(select.children).indexOf(group) : -1,
      groupLabel: group?.label,
    };
  });
}

function positionList(button: HTMLButtonElement, list: HTMLElement) {
  const rect = button.getBoundingClientRect();
  const width = Math.min(rect.width, window.innerWidth - 16);
  list.style.width = `${width}px`;
  list.style.maxHeight = "20rem";
  const height = list.getBoundingClientRect().height;
  const below = Math.max(0, window.innerHeight - rect.bottom - 12);
  const above = Math.max(0, rect.top - 12);
  const flip = height > below && above > below;
  list.style.maxHeight = `min(20rem, ${flip ? above : below}px)`;
  list.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
  list.style.top = `${flip ? rect.top - 4 - list.getBoundingClientRect().height : rect.bottom + 4}px`;
}

export const Select = forwardRef<HTMLButtonElement, SelectProps>(function Select({
  id, className, style, children, disabled, required, tabIndex, title,
  "aria-label": ariaLabel, "aria-labelledby": labelledBy, "aria-describedby": describedBy,
  "aria-invalid": ariaInvalid, onChange, onInvalid, ...props
}, ref) {
  const uid = useId();
  const button = useRef<HTMLButtonElement>(null);
  const carrier = useRef<HTMLSelectElement>(null);
  const wrapper = useRef<HTMLSpanElement>(null);
  const list = useRef<HTMLSpanElement>(null);
  const [snapshot, setSnapshot] = useState({ options: [] as ReturnType<typeof readOptions>, selected: -1, label: "", valid: true });
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [invalid, setInvalid] = useState(false);
  const [implicitLabel, setImplicitLabel] = useState<string>();
  const search = useRef({ text: "", time: 0 });
  const pointer = useRef<"mouse" | "touch" | null>(null);
  const labelClick = useRef(false);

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
        return option.label === other.label && option.disabled === other.disabled
          && option.group === other.group && option.groupLabel === other.groupLabel;
      }) ? previous : next);
    if (next.valid) setInvalid(false);
  }, []);

  useLayoutEffect(sync, [sync, children, props.value, props.defaultValue, required, disabled, open, snapshot.selected]);

  useLayoutEffect(() => {
    const form = carrier.current?.form;
    if (!form) return;
    const reset = () => queueMicrotask(() => sync());
    form.addEventListener("reset", reset);
    return () => form.removeEventListener("reset", reset);
  }, [sync, props.form]);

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
    setOpen(false);
  }

  function choose(index: number) {
    const select = carrier.current;
    close();
    if (!select || index < 0 || select.matches(":disabled") || snapshot.options[index]?.disabled) return;
    if (select.selectedIndex !== index) {
      select.selectedIndex = index;
      select.dispatchEvent(new Event("input", { bubbles: true }));
      select.dispatchEvent(new Event("change", { bubbles: true }));
      sync();
    }
  }

  const enabled = snapshot.options.filter(option => !option.disabled).map(option => option.index);
  const first = enabled[0] ?? -1;
  const last = enabled.at(-1) ?? -1;
  const current = enabled.includes(snapshot.selected) ? snapshot.selected : first;

  function show(index = current) {
    if (button.current?.matches(":disabled")) return;
    setActive(index);
    setOpen(true);
  }

  useLayoutEffect(() => {
    if (!open || !list.current || !button.current) return;
    const popup = list.current;
    const trigger = button.current;
    if (typeof popup.showPopover === "function") popup.showPopover();
    const update = () => positionList(trigger, popup);
    update();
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
    window.addEventListener("scroll", update, true);
    window.addEventListener("resize", update);
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(update) : null;
    observer?.observe(trigger);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("scroll", update, true);
      window.removeEventListener("resize", update);
      observer?.disconnect();
      if (typeof popup.hidePopover === "function") popup.hidePopover();
    };
  }, [open]);

  useLayoutEffect(() => {
    if (open) document.getElementById(`${uid}-option-${active}`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, active, uid]);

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
        else show();
        break;
      case "ArrowDown":
        if (open && !event.altKey) setActive(move(1));
        else if (!open) show();
        break;
      case "ArrowUp":
        if (open && event.altKey) choose(active);
        else if (open) setActive(move(-1));
        else show(first);
        break;
      case "Home":
        show(first);
        break;
      case "End":
        show(last);
        break;
      case "PageUp":
        if (open) setActive(move(-10));
        else show(first);
        break;
      case "PageDown":
        if (open) setActive(move(10));
        else show(last);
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
        show(match ?? (open ? active : current));
        break;
      }
    }
    event.preventDefault();
  }

  function renderOption(option: (typeof snapshot.options)[number]) {
    const selected = snapshot.selected === option.index;
    return <span key={option.index} id={`${uid}-option-${option.index}`} role="option" aria-selected={selected}
      aria-disabled={option.disabled || undefined} data-active={active === option.index}
      className="ui-select-option" onPointerDown={event => {
        if (event.pointerType === "mouse") event.preventDefault();
      }} onClick={event => {
        event.preventDefault();
        if (!option.disabled) {
          button.current?.focus({ preventScroll: true });
          choose(option.index);
        }
      }}>
      <span>{option.label}</span>{selected && <Check size="1em" aria-hidden="true" />}
    </span>;
  }

  const description = [describedBy, invalid && `${uid}-error`].filter(Boolean).join(" ") || undefined;

  return <span ref={wrapper} className={`ui-select ${className ?? ""}`} style={style}>
    <button ref={button} id={id} type="button" className="ui-select-trigger" role="combobox"
      aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? `${uid}-list` : undefined}
      aria-activedescendant={open && active >= 0 ? `${uid}-option-${active}` : undefined}
      aria-label={ariaLabel ?? implicitLabel} aria-labelledby={labelledBy} aria-describedby={description}
      aria-required={required || undefined} aria-invalid={invalid || ariaInvalid} disabled={disabled} tabIndex={tabIndex} title={title}
      onKeyDown={handleKey} onPointerDown={event => {
        if (event.button !== 0 || event.currentTarget.matches(":disabled")) return;
        pointer.current = event.pointerType === "touch" || event.pointerType === "pen" ? "touch" : "mouse";
        if (pointer.current === "mouse") {
          event.preventDefault();
          event.currentTarget.focus({ preventScroll: true });
          if (open) close();
          else show();
        }
      }} onPointerCancel={() => { pointer.current = null; }} onClick={event => {
        // Mouse presses already toggle the list. A forwarded label activation
        // only focuses; a direct synthetic click (e.g. assistive technology)
        // and a touch tap toggle on click.
        if (!labelClick.current && (pointer.current !== "mouse" || event.detail === 0)) {
          if (open) close();
          else show();
        }
        labelClick.current = false;
        pointer.current = null;
        event.currentTarget.focus({ preventScroll: true });
      }} onBlur={() => { if (open) close(); }}>
      <span className="ui-select-value" title={snapshot.label}>{snapshot.label}</span>
      <ChevronDown size="1em" className="ui-select-arrow" aria-hidden="true" />
    </button>
    <select {...props} ref={carrier} hidden aria-hidden="true" tabIndex={-1}
      disabled={disabled} required={required} onChange={event => { onChange?.(event); sync(); }}
      onInvalid={event => {
        onInvalid?.(event);
        if (!event.defaultPrevented) {
          event.preventDefault();
          setInvalid(true);
          button.current?.focus();
        }
      }}>{children}</select>
    {open && <span ref={list} id={`${uid}-list`} role="listbox" popover={typeof HTMLElement.prototype.showPopover === "function" ? "manual" : undefined}
      aria-label={ariaLabel ?? implicitLabel} aria-labelledby={labelledBy} className="ui-select-list" onMouseDown={event => event.preventDefault()}>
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
    {invalid && <span id={`${uid}-error`} role="alert" className="error-text">Bitte wählen Sie einen Eintrag aus.</span>}
  </span>;
});
