import { fireEvent, within } from "@testing-library/react";
import { chooseOption } from "./select";

export function nativeDate(field: HTMLElement): HTMLInputElement {
  const carrier = field.closest(".ui-date")?.querySelector<HTMLInputElement>(".ui-date-carrier");
  if (!carrier) throw new Error("Missing date carrier");
  return carrier;
}

export function dateValue(field: HTMLElement): string {
  return nativeDate(field).value;
}

export function typeDate(field: HTMLElement, text: string) {
  fireEvent.change(field, { target: { value: text } });
  fireEvent.blur(field);
}

export function typeDateTime(field: HTMLElement, date: string, time: string) {
  typeDate(field, date);
  typeDate(within(field.closest<HTMLElement>(".ui-date")!).getByLabelText("Uhrzeit"), time);
}

export function pickDate(field: HTMLElement, iso: string) {
  const wrapper = within(field.closest<HTMLElement>(".ui-date")!);
  fireEvent.click(wrapper.getByRole("button", { name: "Kalender öffnen" }));
  const calendar = within(wrapper.getByRole("dialog", { name: "Datum wählen" }));
  const [year, month, day] = iso.split("-");
  chooseOption(calendar.getByRole("combobox", { name: "Jahr" }), year);
  chooseOption(calendar.getByRole("combobox", { name: "Monat" }), String(Number(month) - 1));
  fireEvent.click(calendar.getAllByRole("gridcell").find(cell => cell.textContent === String(Number(day)))!);
}
