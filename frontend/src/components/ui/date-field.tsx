import {
  forwardRef, useId, useImperativeHandle, useLayoutEffect, useRef, useState,
  type ComponentPropsWithoutRef, type KeyboardEvent,
} from "react";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { formatDate } from "../../lib/format";
import { berlinToday, completeDate, parseGermanDate, parseGermanTime } from "../../lib/germanDate";
import { firstInvalid, implicitLabelText } from "./form-control";
import { placePopup, useAnchoredPopup } from "./popup";
import { Select } from "./select";
import "./date-field.css";

type DateProps = Omit<ComponentPropsWithoutRef<"input">, "type" | "size"> & { withTime?: boolean };
const invalidDate = "Bitte geben Sie ein gültiges Datum im Format TT.MM.JJJJ ein.";
const invalidTime = "Bitte geben Sie eine Uhrzeit im Format HH:MM ein.";
const monthName = new Intl.DateTimeFormat("de-DE", { month: "long", timeZone: "UTC" });
const months = Array.from({ length: 12 }, (_, i) => monthName.format(new Date(Date.UTC(2026, i, 1))));
const longDate = new Intl.DateTimeFormat("de-DE", { dateStyle: "full", timeZone: "UTC" });
const weekdays = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];
const lowerBound = "1000-01-01";
const upperBound = "9999-12-31";

function isoDate(date: Date) {
  return date.toISOString().slice(0, 10);
}

function weekdaysBefore(date: Date) {
  return (date.getUTCDay() + 6) % 7;
}

function moveDays(iso: string, count: number) {
  const date = new Date(iso);
  date.setUTCDate(date.getUTCDate() + count);
  return date.getUTCFullYear() < 1000 ? lowerBound : date.getUTCFullYear() > 9999 ? upperBound : isoDate(date);
}

function moveMonths(iso: string, count: number) {
  const date = new Date(iso);
  const day = date.getUTCDate();
  date.setUTCDate(1);
  date.setUTCMonth(date.getUTCMonth() + count);
  if (date.getUTCFullYear() < 1000) return lowerBound;
  if (date.getUTCFullYear() > 9999) return upperBound;
  const last = new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 0)).getUTCDate();
  date.setUTCDate(Math.min(day, last));
  return isoDate(date);
}

function clamp(date: string, min: string, max: string) {
  return date < min ? min : date > max ? max : date;
}

const RING_ROOM = 8;

function focusCalendarControl(control?: HTMLElement | null) {
  if (!control) return;
  control.focus({ preventScroll: true });
  const calendar = control.closest<HTMLElement>(".ui-date-calendar");
  if (!calendar?.clientHeight) return;
  const bounds = control.getBoundingClientRect();
  const top = calendar.getBoundingClientRect().top + calendar.clientTop;
  const bottom = top + calendar.clientHeight;
  // Keep the calendar's padding around the control so its focus ring is never cut.
  if (bounds.top - RING_ROOM < top) calendar.scrollTop += bounds.top - RING_ROOM - top;
  else if (bounds.bottom + RING_ROOM > bottom) calendar.scrollTop += bounds.bottom + RING_ROOM - bottom;
}

type CalendarProps = {
  id: string; selected: string; active: string; min: string; max: string; today: string;
  onMove: (date: string) => void; onChoose: (date: string) => void; onClose: () => void;
};

const Calendar = forwardRef<HTMLSpanElement, CalendarProps>(function Calendar({
  id, active, selected, min, max, today, onMove, onChoose, onClose,
}, ref) {
  const year = Number(active.slice(0, 4));
  const month = Number(active.slice(5, 7)) - 1;
  const currentYear = Number(today.slice(0, 4));
  const firstYear = Math.max(Number(min.slice(0, 4)), currentYear - 100);
  const lastYear = Math.min(Number(max.slice(0, 4)), currentYear + 30);
  const years = Array.from({ length: lastYear - firstYear + 1 }, (_, index) => firstYear + index);
  if (year < firstYear) years.unshift(year);
  else if (year > lastYear) years.push(year);
  const first = new Date(Date.UTC(year, month, 1));
  const lastDay = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
  const offset = weekdaysBefore(first);
  const cell = useRef<HTMLTableCellElement>(null);

  function navigate(next: string) {
    onMove(clamp(next, min, max));
  }

  function handleKey(event: KeyboardEvent<HTMLSpanElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key === "Tab") {
      // Select handles its own Tab commit before the calendar moves focus.
      const stops = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("button:not(:disabled), .ui-date-day[tabindex='0']"));
      const index = stops.indexOf(document.activeElement as HTMLElement);
      const next = stops[(index + (event.shiftKey ? -1 : 1) + stops.length) % stops.length];
      event.preventDefault();
      focusCalendarControl(next);
      return;
    }
    if (event.target !== cell.current) return;
    const offsets: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    switch (event.key) {
      case "Enter":
      case " ": onChoose(active); break;
      case "Home": navigate(moveDays(active, -weekdaysBefore(new Date(active)))); break;
      case "End": navigate(moveDays(active, 6 - weekdaysBefore(new Date(active)))); break;
      case "PageUp": navigate(moveMonths(active, event.shiftKey ? -12 : -1)); break;
      case "PageDown": navigate(moveMonths(active, event.shiftKey ? 12 : 1)); break;
      default:
        if (!(event.key in offsets)) return;
        navigate(moveDays(active, offsets[event.key]));
    }
    event.preventDefault();
    event.stopPropagation();
  }

  useLayoutEffect(() => {
    // When the grid owns focus, changing month can detach the old focused cell.
    if (!document.activeElement?.closest(".ui-date-header")) {
      focusCalendarControl(cell.current);
    }
  }, [active]);

  return <span ref={ref} id={id} role="dialog" aria-modal="true" aria-label="Datum wählen"
    popover={typeof HTMLElement.prototype.showPopover === "function" ? "manual" : undefined}
    className="ui-date-calendar" onKeyDown={handleKey}
    onClick={event => event.preventDefault()} onInput={event => event.stopPropagation()} onChange={event => event.stopPropagation()}>
    <span className="actions ui-date-header">
      <button type="button" className="ui-date-nav" aria-label="Vorheriger Monat"
        disabled={active.slice(0, 7) === min.slice(0, 7)} onClick={() => navigate(moveMonths(active, -1))}><ChevronLeft size="1em" /></button>
      <Select aria-label="Monat" value={String(month)} onChange={event => navigate(moveMonths(active, Number(event.target.value) - month))}>
        {months.map((label, index) => {
          const prefix = `${year}-${String(index + 1).padStart(2, "0")}`;
          return <option key={label} value={index} disabled={prefix < min.slice(0, 7) || prefix > max.slice(0, 7)}>{label}</option>;
        })}
      </Select>
      <Select aria-label="Jahr" value={String(year)} onChange={event => navigate(moveMonths(active, (Number(event.target.value) - year) * 12))}>
        {years.map(y => <option key={y}>{y}</option>)}
      </Select>
      <button type="button" className="ui-date-nav" aria-label="Nächster Monat"
        disabled={active.slice(0, 7) === max.slice(0, 7)} onClick={() => navigate(moveMonths(active, 1))}><ChevronRight size="1em" /></button>
    </span>
    <span aria-live="polite" className="sr-only">{months[month]} {year}</span>
    <table role="grid" aria-label={`${months[month]} ${year}`}>
      <thead><tr>{weekdays.map(day => <th key={day} scope="col" abbr={day}>{day.slice(0, 2)}</th>)}</tr></thead>
      <tbody>{Array.from({ length: 6 }, (_, week) => <tr key={week}>
        {Array.from({ length: 7 }, (_, column) => {
          const day = week * 7 + column - offset + 1;
          if (day < 1 || day > lastDay) return <td key={column} />;
          const iso = isoDate(new Date(Date.UTC(year, month, day)));
          const disabled = iso < min || iso > max;
          return <td key={column} className="ui-date-day" role="gridcell" ref={iso === active ? cell : undefined}
            tabIndex={iso === active ? 0 : -1} aria-selected={iso === selected} aria-disabled={disabled || undefined}
            aria-current={iso === today ? "date" : undefined}
            aria-label={longDate.format(new Date(iso)) + (iso === today ? ", heute" : "")}
            onMouseDown={event => { if (disabled) event.preventDefault(); }}
            onClick={event => {
              // Keep the cell mounted through release. Consume the click itself,
              // including label activation, without intercepting a later gesture.
              event.preventDefault();
              event.stopPropagation();
              if (!disabled) onChoose(iso);
            }}>{day}</td>;
        })}
      </tr>)}</tbody>
    </table>
  </span>;
});

export const DateField = forwardRef<HTMLInputElement, DateProps>(function DateField({
  withTime = false, name, form, value, defaultValue, min, max, step, required, disabled, readOnly, onChange, onInput, onInvalid,
  onBlur, onKeyDown, onFocus, onClick, className, style, id, placeholder = "TT.MM.JJJJ",
  "aria-label": ariaLabel, "aria-labelledby": labelledBy, "aria-describedby": describedBy, "aria-invalid": ariaInvalid, ...props
}, ref) {
  const uid = useId();
  const initial = String(value ?? defaultValue ?? "");
  const input = useRef<HTMLInputElement>(null);
  const timeInput = useRef<HTMLInputElement>(null);
  const wrapper = useRef<HTMLSpanElement>(null);
  const carrier = useRef<HTMLInputElement>(null);
  const popup = useRef<HTMLSpanElement>(null);
  const [text, setText] = useState(formatDate(initial.split("T")[0]));
  const [time, setTime] = useState(initial.split("T")[1] ?? "");
  const [message, setMessage] = useState("");
  const [implicitLabel, setImplicitLabel] = useState<string>();
  const [active, setActive] = useState("");
  const lastValue = useRef(initial);
  const invalidTimer = useRef(0);
  const today = berlinToday();
  const minDate = parseGermanDate(String(min ?? "").split("T")[0]) ?? lowerBound;
  const maxDate = parseGermanDate(String(max ?? "").split("T")[0]) ?? upperBound;
  const open = !!active;
  useImperativeHandle(ref, () => input.current!, []);

  function parsed(dateText: string, timeText: string) {
    const date = parseGermanDate(dateText);
    const clock = withTime ? parseGermanTime(timeText) : null;
    const empty = !dateText.trim() && (!withTime || !timeText.trim());
    const error = empty ? "" : !date ? invalidDate : withTime && !clock ? invalidTime : "";
    return { date, clock, error, iso: !error && date ? date + (withTime ? "T" + clock : "") : "" };
  }

  function validationMessage() {
    const native = carrier.current!;
    if (native.validity.customError) return native.validationMessage;
    if (native.validity.rangeUnderflow) return `Bitte geben Sie ein Datum ab dem ${formatDate(String(min).split("T")[0])} ein.`;
    if (native.validity.rangeOverflow) return `Bitte geben Sie ein Datum bis zum ${formatDate(String(max).split("T")[0])} ein.`;
    return native.validity.valueMissing ? "Bitte geben Sie ein Datum ein." : native.validationMessage;
  }

  function emit(iso: string) {
    const native = carrier.current!;
    if (native.value !== iso) {
      // Use the native setter so React observes the value change on the input event.
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(native, iso);
      native.dispatchEvent(new Event("input", { bubbles: true }));
      native.dispatchEvent(new Event("change", { bubbles: true }));
    }
    lastValue.current = native.value;
  }

  function edit(dateText: string, timeText: string, commit: boolean, immediate: boolean) {
    const next = parsed(dateText, timeText);
    const native = carrier.current!;
    native.setCustomValidity(next.error);
    setText(commit && next.date ? formatDate(next.date) : dateText);
    setTime(commit && next.clock ? next.clock : timeText);
    if (commit || immediate) emit(next.iso);
    // Incomplete edits are validated before any attempted form submission.
    const feedback = commit ? validationMessage() : message && validationMessage();
    setMessage(native.validity.valueMissing && !next.error ? "" : feedback);
    return next.date;
  }

  function close(restore = false) {
    setActive("");
    if (restore) input.current?.focus({ preventScroll: true });
  }

  function show() {
    if (readOnly || input.current?.matches(":disabled") || minDate > maxDate) return;
    const date = edit(text, time, true, true);
    setActive(clamp(date ?? today, minDate, maxDate));
  }

  // A controlled value changed outside the editing operation replaces the draft.
  useLayoutEffect(() => {
    const native = carrier.current!;
    if (native.value !== lastValue.current) {
      lastValue.current = native.value;
      const [date, clock = ""] = native.value.split("T");
      if (document.activeElement !== input.current || parseGermanDate(text) !== date) setText(formatDate(date));
      setTime(clock);
      native.setCustomValidity("");
      setMessage("");
    }
    if (native.validity.valid && message) setMessage("");
  }, [value, text, time, message, min, max, required, disabled, readOnly]);

  // Caller labels can change without a prop change. Read every commit, updating state only on a text change.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    if (ariaLabel || labelledBy) return;
    const labels = input.current?.labels;
    const label = labels?.length ? implicitLabelText(labels, wrapper.current) || undefined : undefined;
    if (label !== implicitLabel) setImplicitLabel(label);
  });

  useLayoutEffect(() => {
    const field = input.current!;
    const measure = () => {
      const fieldStyle = getComputedStyle(field);
      wrapper.current!.style.display = ["block", "flex", "grid"].includes(fieldStyle.display) ? "grid" : "inline-grid";
      if (!readOnly) {
        const font = parseFloat(fieldStyle.fontSize) || 16;
        const padding = parseFloat(fieldStyle.paddingInlineStart) || 0;
        const width = font + 2 * (padding + (parseFloat(fieldStyle.borderInlineEndWidth) || 0));
        wrapper.current!.style.setProperty("--date-icon-width", `${width}px`);
        field.style.paddingInlineEnd = "var(--date-icon-hit-width)";
        wrapper.current!.style.setProperty("--date-icon-radius", fieldStyle.borderTopRightRadius);
        wrapper.current!.style.setProperty("--date-icon-font", fieldStyle.fontSize);
        wrapper.current!.style.setProperty("--date-icon-padding", fieldStyle.paddingInlineStart);
      }
    };
    measure();
    const observer = typeof ResizeObserver === "function" ? new ResizeObserver(measure) : null;
    observer?.observe(field);
    return () => observer?.disconnect();
  }, [className, style, readOnly]);

  useLayoutEffect(() => () => window.clearTimeout(invalidTimer.current), []);

  function place() {
    return placePopup(input.current!, popup.current!, {
      // Wide enough that „September“ and the year stand whole in the header selects.
      width: window.matchMedia?.("(pointer: coarse)").matches ? 344 : 320, overflow: "clamp",
    });
  }
  useAnchoredPopup(open, input, popup, wrapper, {
    place,
    start: () => {
      if (!place()) { close(); return false; }
      focusCalendarControl(popup.current!.querySelector<HTMLElement>(".ui-date-day[tabindex='0']"));
      return true;
    },
    close: () => close(),
  });

  const description = [describedBy, message && `${uid}-error`].filter(Boolean).join(" ") || undefined;

  return <span ref={wrapper} className={`ui-date ${withTime ? "ui-date-time" : ""}`} data-open={open}>
    <span className="ui-date-entry">
      <input {...props} type="text" ref={input} id={id} form={form} className={className} style={style}
        value={text} size={12} placeholder={placeholder} autoComplete="off" inputMode="numeric" spellCheck={false}
        disabled={disabled} readOnly={readOnly} aria-label={ariaLabel ?? implicitLabel} aria-labelledby={labelledBy}
        aria-describedby={description} aria-invalid={!!message || ariaInvalid} aria-required={required}
        aria-keyshortcuts="Alt+ArrowDown"
        onFocus={event => { if (open) close(); onFocus?.(event); }}
        onClick={event => { if (open) close(); onClick?.(event); }}
        onInput={event => event.stopPropagation()}
        onChange={event => {
          event.stopPropagation();
          const typed = event.target.value;
          // Accept a pasted native datetime as well as independent date and time entry.
          const [dateText, pastedTime] = withTime ? typed.split("T") : [typed];
          const next = parsed(dateText, pastedTime ?? time);
          edit(dateText, pastedTime ?? time, false, (!typed || !!next.date && completeDate(dateText)) && (!withTime || !next.error));
        }}
        onBlur={event => { edit(event.target.value, time, true, true); onBlur?.(event); }}
        onKeyDown={event => {
          onKeyDown?.(event);
          if (event.defaultPrevented) return;
          if (event.key === "ArrowDown" && event.altKey) { event.preventDefault(); show(); }
          if (event.key === "Enter") edit(text, time, true, true);
        }} />
      {!readOnly && <button type="button" className="ui-date-icon" aria-label="Kalender öffnen" aria-haspopup="dialog"
        aria-expanded={open} aria-controls={open ? `${uid}-calendar` : undefined} disabled={disabled} tabIndex={-1}
        onPointerDown={event => event.preventDefault()}
        onClick={event => { event.preventDefault(); if (open) close(true); else show(); }}><CalendarDays size="1em" aria-hidden="true" /></button>}
    </span>
    {withTime && <input type="text" className={className} ref={timeInput} value={time} aria-label="Uhrzeit" form={form}
      disabled={disabled} readOnly={readOnly} placeholder="HH:MM" size={5} autoComplete="off" inputMode="numeric"
      spellCheck={false} aria-describedby={description} aria-invalid={!!message || ariaInvalid}
      onInput={event => event.stopPropagation()}
      onChange={event => {
        event.stopPropagation();
        const clock = event.target.value;
        edit(text, clock, false, /^\d{1,2}[:.]\d{2}$|^\d{4}$/.test(clock) && !!parseGermanTime(clock));
      }}
      onBlur={event => edit(text, event.target.value, true, true)}
      onKeyDown={event => { if (event.key === "Enter") edit(text, time, true, true); }} />}
    <input ref={carrier} className="ui-date-carrier" type={withTime ? "datetime-local" : "date"} name={name} form={form}
      value={value} defaultValue={defaultValue} min={min} max={max} step={step} disabled={disabled} readOnly={readOnly}
      required={required} tabIndex={-1} aria-hidden="true" onInput={onInput} onChange={onChange}
      onInvalid={event => {
        onInvalid?.(event);
        if (event.defaultPrevented) return;
        event.preventDefault();
        setMessage(validationMessage());
        if (firstInvalid(event.currentTarget)) {
          const target = withTime && message === invalidTime ? timeInput.current : input.current;
          target?.focus();
          window.clearTimeout(invalidTimer.current);
          invalidTimer.current = window.setTimeout(() => {
            if (carrier.current && firstInvalid(carrier.current) && !carrier.current.validity.valid) target?.focus();
          }, 0);
        }
      }} />
    {open && <Calendar ref={popup} id={`${uid}-calendar`} selected={parseGermanDate(text) ?? ""} active={active}
      min={minDate} max={maxDate} today={today} onMove={setActive} onClose={() => close(true)}
      onChoose={date => { edit(formatDate(date), time, true, true); close(true); }} />}
    {message && <span id={`${uid}-error`} className="ui-date-error error-text" role="alert">{message}</span>}
  </span>;
});

export const DateTimeField = forwardRef<HTMLInputElement, Omit<DateProps, "withTime">>(function DateTimeField(props, ref) {
  return <DateField {...props} ref={ref} withTime />;
});
