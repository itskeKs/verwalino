import { fireEvent, within } from "@testing-library/react";

export function nativeSelect(field: HTMLElement): HTMLSelectElement {
  if (field instanceof HTMLSelectElement) return field;
  const carrier = field.closest(".ui-select")?.querySelector("select");
  if (!carrier) throw new Error("Missing select carrier");
  return carrier;
}

export function chooseOption(field: HTMLElement, valueOrLabel: string) {
  const carrier = nativeSelect(field);
  const option = Array.from(carrier.options).find(option => option.value === valueOrLabel)
    ?? Array.from(carrier.options).find(option => option.label === valueOrLabel);
  if (!option) throw new Error(`Missing option: ${valueOrLabel}`);
  if (field === carrier) {
    fireEvent.change(carrier, { target: { value: option.value } });
    return;
  }
  fireEvent.keyDown(field, { key: "Enter" });
  const list = document.getElementById(field.getAttribute("aria-controls") ?? "");
  if (!list) throw new Error("Missing open list");
  fireEvent.click(within(list).getAllByRole("option")[option.index]);
}
