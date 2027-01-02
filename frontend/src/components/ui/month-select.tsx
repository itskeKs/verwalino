import type { ComponentPropsWithoutRef } from "react";
import { Select } from "./select";

const months = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];

/**
 * The named months with the values 1–12. `emptyLabel` adds a leading choice with the value "" for a month that may be
 * left out („Ohne Monat“) or that must be chosen on purpose („Bitte ausdrücklich wählen“); without it the list has no
 * empty choice.
 */
export function MonthSelect({ label, emptyLabel, ...props }: Omit<ComponentPropsWithoutRef<typeof Select>, "children"> & { label: string; emptyLabel?: string }) {
  return <label className="select-caption-stack">{label}
    <Select {...props}>
      {emptyLabel !== undefined && <option value="">{emptyLabel}</option>}
      {months.map((name, index) => <option key={name} value={index + 1}>{name}</option>)}
    </Select>
  </label>;
}
